/* Read pinned scrcpy 5.2 H.264 media/session packets from stdin.
 * Return timestamped JPEGs only. No Android input, credentials or network.
 * Session flag bit63; codec config bit62; key flag bit61; PTS in us.
 * Protocol: https://github.com/Genymobile/scrcpy/blob/v5.2/doc/develop.md
 */
#include <libavcodec/avcodec.h>
#include <libavutil/avutil.h>
#include <libavutil/buffer.h>
#include <libavutil/imgutils.h>
#include <libswscale/swscale.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <limits.h>

#define SESSION_FLAG (UINT64_C(1)<<63)
#define CONFIG_FLAG (UINT64_C(1)<<62)
#define KEY_FLAG (UINT64_C(1)<<61)
#define PTS_MASK (KEY_FLAG-1)
static uint32_t get32(const uint8_t *p) {
    return (uint32_t)p[0]<<24 | (uint32_t)p[1]<<16 | (uint32_t)p[2]<<8 | p[3];
}
static uint64_t get64(const uint8_t *p) {return ((uint64_t)get32(p)<<32)|get32(p+4);}
static void put32(uint8_t *p,uint32_t x) {
    p[0]=(uint8_t)(x>>24);p[1]=(uint8_t)(x>>16);p[2]=(uint8_t)(x>>8);p[3]=(uint8_t)x;
}
static void put64(uint8_t *p,uint64_t x){put32(p,(uint32_t)(x>>32));put32(p+4,(uint32_t)x);}
static uint64_t wall_ns(void){
    struct timespec t;if(clock_gettime(CLOCK_REALTIME,&t))return 0;
    return (uint64_t)t.tv_sec*1000000000ULL+(uint64_t)t.tv_nsec;
}
static int readn(void *data,size_t n) {
    size_t i=0;while(i<n){size_t q=fread((uint8_t*)data+i,1,n-i,stdin);if(!q)return i?-1:0;i+=q;}return 1;
}
typedef struct {
    AVCodecContext *dec,*enc; AVFrame *raw,*jpeg;
    struct SwsContext *sws; uint32_t session,w,h;
    struct {int64_t pts;uint64_t received;} stamp[128]; unsigned cursor;
} State;
static void free_encoder(State *s){
    avcodec_free_context(&s->enc);av_frame_free(&s->jpeg);sws_freeContext(s->sws);s->sws=NULL;
    s->w=s->h=0;
}
static int decoder(State *s){
    avcodec_free_context(&s->dec);
    const AVCodec *codec=avcodec_find_decoder(AV_CODEC_ID_H264);
    if(!codec || !(s->dec=avcodec_alloc_context3(codec)))return -1;
    s->dec->pkt_timebase=(AVRational){1,1000000};
    s->dec->flags|=AV_CODEC_FLAG_LOW_DELAY;
#ifdef AV_CODEC_FLAG_COPY_OPAQUE
    s->dec->flags|=AV_CODEC_FLAG_COPY_OPAQUE;
#endif
    // Single-frame low-latency decode, without a frame-thread queue.
    s->dec->thread_count=1;
    for(unsigned i=0;i<128;i++)s->stamp[i].pts=AV_NOPTS_VALUE;
    s->cursor=0;
    return avcodec_open2(s->dec,codec,NULL);
}
static int encoder(State *s,unsigned w,unsigned h){
    if(s->enc && s->w==w && s->h==h)return 0;
    free_encoder(s);
    const AVCodec *codec=avcodec_find_encoder(AV_CODEC_ID_MJPEG);
    if(!codec || !(s->enc=avcodec_alloc_context3(codec)))return -1;
    s->enc->width=(int)w;s->enc->height=(int)h;
    s->enc->time_base=(AVRational){1,1000000};
    s->enc->pix_fmt=AV_PIX_FMT_YUVJ420P;s->enc->color_range=AVCOL_RANGE_JPEG;
    s->enc->flags|=AV_CODEC_FLAG_QSCALE;s->enc->global_quality=3*FF_QP2LAMBDA;
    s->enc->thread_count=1;
    if(avcodec_open2(s->enc,codec,NULL)<0)return -1;
    s->jpeg=av_frame_alloc();if(!s->jpeg)return -1;
    s->jpeg->format=s->enc->pix_fmt;s->jpeg->width=(int)w;s->jpeg->height=(int)h;
    s->jpeg->color_range=AVCOL_RANGE_JPEG;
    if(av_frame_get_buffer(s->jpeg,32)<0)return -1;
    s->w=w;s->h=h;return 0;
}
static uint64_t received(State *s,AVFrame *frame){
    if(frame->opaque_ref && frame->opaque_ref->size==sizeof(uint64_t)){
        uint64_t n;memcpy(&n,frame->opaque_ref->data,sizeof(n));if(n)return n;
    }
    for(unsigned i=0;i<128;i++)if(s->stamp[i].pts==frame->pts)return s->stamp[i].received;
    return 0;
}
static int picture(State *s){
    AVFrame *f=s->raw;
    // A decoded frame without a real packet timestamp is not a publishable
    // owner observation. Never use local display time as source capture time.
    uint64_t at=received(s,f);
    if(f->pts==AV_NOPTS_VALUE || !at || f->width<=0 || f->height<=0)return 0;
    if(encoder(s,(unsigned)f->width,(unsigned)f->height)<0)return -1;
    s->sws=sws_getCachedContext(s->sws,f->width,f->height,(enum AVPixelFormat)f->format,
        f->width,f->height,AV_PIX_FMT_YUVJ420P,SWS_FAST_BILINEAR,NULL,NULL,NULL);
    if(!s->sws || av_frame_make_writable(s->jpeg)<0)return -1;
    if(sws_scale(s->sws,(const uint8_t * const*)f->data,f->linesize,0,f->height,s->jpeg->data,s->jpeg->linesize)<0)return -1;
    s->jpeg->pts=f->pts;s->jpeg->quality=3*FF_QP2LAMBDA;
    if(avcodec_send_frame(s->enc,s->jpeg)<0)return -1;
    AVPacket *p=av_packet_alloc();if(!p)return -1;
    int rc=avcodec_receive_packet(s->enc,p);
    if(rc<0){av_packet_free(&p);return rc==AVERROR(EAGAIN)?0:-1;}
    uint8_t head[36];memcpy(head,"QOV1",4);put32(head+4,s->session);
    put64(head+8,(uint64_t)f->pts);put64(head+16,at);put32(head+24,s->w);put32(head+28,s->h);put32(head+32,(uint32_t)p->size);
    int ok=fwrite(head,1,sizeof(head),stdout)==sizeof(head) && fwrite(p->data,1,p->size,stdout)==(size_t)p->size && !fflush(stdout);
    av_packet_free(&p);return ok?0:-1;
}
static int drain(State *s){
    int rc;while((rc=avcodec_receive_frame(s->dec,s->raw))==0){
        int ok=picture(s);av_frame_unref(s->raw);if(ok<0)return -1;
    }
    return rc==AVERROR(EAGAIN)||rc==AVERROR_EOF?0:-1;
}
int main(void){
    av_log_set_level(AV_LOG_ERROR);
    uint8_t head[12],codec[4];uint8_t *config=NULL;size_t config_len=0;
    State s={0};s.raw=av_frame_alloc();
    if(!s.raw||readn(codec,4)!=1||memcmp(codec,"h264",4))return 2;
    int result=0,r;
    while((r=readn(head,12))==1){
        uint64_t flags=get64(head);
        if(flags&SESSION_FLAG){
            // Session metadata carries current actual video geometry.
            if(!get32(head+4)||!get32(head+8)){result=3;break;}
            ++s.session;free_encoder(&s);av_freep(&config);config_len=0;
            if(decoder(&s)<0){result=4;break;}continue;
        }
        uint32_t n=get32(head+8);
        if(!s.dec||!n||n>INT_MAX-AV_INPUT_BUFFER_PADDING_SIZE){result=5;break;}
        if(flags&CONFIG_FLAG){
            av_freep(&config);config=av_malloc(n+AV_INPUT_BUFFER_PADDING_SIZE);
            if(!config||readn(config,n)!=1){result=6;break;}
            config_len=n;memset(config+n,0,AV_INPUT_BUFFER_PADDING_SIZE);continue;
        }
        if(config_len+(size_t)n>INT_MAX-AV_INPUT_BUFFER_PADDING_SIZE){result=7;break;}
        AVPacket *pkt=av_packet_alloc();
        if(!pkt||av_new_packet(pkt,(int)(config_len+n))<0){av_packet_free(&pkt);result=8;break;}
        if(config_len)memcpy(pkt->data,config,config_len);
        if(readn(pkt->data+config_len,n)!=1){av_packet_free(&pkt);result=9;break;}
        av_freep(&config);config_len=0;
        uint64_t at=wall_ns();pkt->pts=pkt->dts=(int64_t)(flags&PTS_MASK);
        pkt->time_base=(AVRational){1,1000000};
        if(flags&KEY_FLAG)pkt->flags|=AV_PKT_FLAG_KEY;
        unsigned idx=s.cursor++%128;s.stamp[idx].pts=pkt->pts;s.stamp[idx].received=at;
#ifdef AV_CODEC_FLAG_COPY_OPAQUE
        pkt->opaque_ref=av_buffer_alloc(sizeof(at));if(pkt->opaque_ref)memcpy(pkt->opaque_ref->data,&at,sizeof(at));
#endif
        int rc=avcodec_send_packet(s.dec,pkt);
        if(rc==AVERROR(EAGAIN)){if(drain(&s)<0){av_packet_free(&pkt);result=10;break;}rc=avcodec_send_packet(s.dec,pkt);}
        av_packet_free(&pkt);
        if(rc<0||drain(&s)<0){result=11;break;}
    }
    if(r<0&&!result)result=12;
    av_freep(&config);avcodec_free_context(&s.dec);free_encoder(&s);av_frame_free(&s.raw);return result;
}
