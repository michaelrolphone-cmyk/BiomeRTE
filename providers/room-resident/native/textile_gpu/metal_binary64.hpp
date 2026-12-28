// Experimental integer implementation of IEEE-754 binary64 for Metal
// devices without native FP64. No production backend selects this file.
// The exact raw binary64 encoding is preserved across the device boundary.
// All basic operations use guard/round/sticky, round-to-nearest ties-even.
#ifdef __METAL_VERSION__
using Bits64=ulong;
#else
using Bits64=uint64_t;
#endif
struct Soft64 {
 Bits64 bits;
 static Bits64 signMask(){return 0x8000000000000000ul;}
 static Bits64 expMask(){return 0x7ff0000000000000ul;}
 static Bits64 fracMask(){return 0x000ffffffffffffful;}
 static Bits64 hidden(){return 0x0010000000000000ul;}
 static Soft64 raw(Bits64 b){Soft64 a;a.bits=b;return a;}
 static Soft64 nan(){return raw(0x7ff8000000000000ul);}
 static Soft64 inf(bool sign){return raw((sign?signMask():0)|expMask());}
 static Soft64 zero(bool sign=false){return raw(sign?signMask():0);}
 Soft64():bits(0){}
 Soft64(int x){bool s=x<0;Bits64 a=s?Bits64(-Bits64(x)):Bits64(x);*this=integer(a,s);}
 Soft64(unsigned int x){*this=integer(x,false);}
 static Soft64 integer(Bits64 a,bool sign){
   if(!a)return zero(sign);int e=0;Bits64 t=a;while(t>>1){t>>=1;e++;}
   Bits64 s=e<=55?a<<(55-e):jam(a,e-55);return pack(sign,e,s);
 }
 bool sign()const{return bits&signMask();}
 bool isNan()const{return (bits&expMask())==expMask()&&(bits&fracMask())!=0;}
 bool isInf()const{return (bits&~signMask())==expMask();}
 bool finite()const{return (bits&expMask())!=expMask();}
 explicit operator bool()const{return (bits&~signMask())!=0;}
 static Bits64 jam(Bits64 a,int distance){
   if(distance<=0)return a;
   if(distance>=64)return a?1:0;
   return (a>>distance)|Bits64((a<<(64-distance))!=0);
 }
 struct Unpacked{Bits64 m;int e;bool sign;};
 Unpacked unpack()const{
   int exponent=int((bits&expMask())>>52);
   Bits64 m=bits&fracMask();int e=exponent?exponent-1023:-1022;
   if(exponent)m|=hidden();
   else if(m)while(m<hidden()){m<<=1;e--;}
   return {m,e,sign()};
 }
 static Soft64 pack(bool sign,int e,Bits64 s){
   if(!s)return zero(sign);
   while(s>=0x0100000000000000ul){s=jam(s,1);e++;}
   while(s<0x0080000000000000ul){s<<=1;e--;}
   if(e< -1022){s=jam(s,-1022-e);e=-1022;}
   Bits64 m=s>>3,tail=s&7;
   if(tail>4||(tail==4&&(m&1)))m++;
   if(m>=0x0020000000000000ul){m>>=1;e++;}
   if(e>1023)return inf(sign);
   if(!m)return zero(sign);
   Bits64 exponent=(e==-1022&&m<hidden())?0:Bits64(e+1023)<<52;
   return raw((sign?signMask():0)|exponent|(m&fracMask()));
 }
};
inline Soft64 operator-(Soft64 a){return Soft64::raw(a.bits^Soft64::signMask());}
inline Soft64 operator+(Soft64 a,Soft64 b){
 if(a.isNan()||b.isNan())return Soft64::nan();
 if(a.isInf()||b.isInf())return a.isInf()&&b.isInf()&&a.sign()!=b.sign()?Soft64::nan():a.isInf()?a:b;
 if(!a&&!b)return Soft64::zero(a.sign()&&b.sign());
 if(!a)return b;if(!b)return a;
 auto x=a.unpack(),y=b.unpack();
 if(x.e<y.e||(x.e==y.e&&x.m<y.m)){auto t=x;x=y;y=t;}
 Bits64 p=x.m<<3,q=Soft64::jam(y.m<<3,x.e-y.e);
 if(x.sign==y.sign)return Soft64::pack(x.sign,x.e,p+q);
 if(p==q)return Soft64::zero();
 return Soft64::pack(x.sign,x.e,p-q);
}
inline Soft64 operator-(Soft64 a,Soft64 b){return a+(-b);}
inline Soft64 operator*(Soft64 a,Soft64 b){
 bool sign=a.sign()!=b.sign();
 if(a.isNan()||b.isNan()||(a.isInf()&&!b)||(b.isInf()&&!a))return Soft64::nan();
 if(a.isInf()||b.isInf())return Soft64::inf(sign);
 if(!a||!b)return Soft64::zero(sign);
 auto x=a.unpack(),y=b.unpack();
 Bits64 a0=x.m&0xfffffffful,a1=x.m>>32,b0=y.m&0xfffffffful,b1=y.m>>32;
 Bits64 p0=a0*b0,p1=a0*b1,p2=a1*b0,p3=a1*b1,mid=(p0>>32)+(p1&0xfffffffful)+(p2&0xfffffffful);
 Bits64 lo=(mid<<32)|(p0&0xfffffffful),hi=p3+(p1>>32)+(p2>>32)+(mid>>32);
 int extra=(hi&(1ul<<41))?1:0,shift=49+extra;
 Bits64 m=(hi<<(64-shift))|(lo>>shift)|Bits64((lo<<(64-shift))!=0);
 return Soft64::pack(sign,x.e+y.e+extra,m);
}
inline Soft64 operator/(Soft64 a,Soft64 b){
 bool sign=a.sign()!=b.sign();
 if(a.isNan()||b.isNan()||(a.isInf()&&b.isInf())||(!a&&!b))return Soft64::nan();
 if(a.isInf()||!b)return Soft64::inf(sign);
 if(!a||b.isInf())return Soft64::zero(sign);
 auto x=a.unpack(),y=b.unpack();int e=x.e-y.e;
 Bits64 rem=x.m,q=1;if(rem<y.m){rem<<=1;e--;}rem-=y.m;
 for(int i=0;i<55;i++){rem<<=1;q<<=1;if(rem>=y.m){rem-=y.m;q|=1;}}
 if(rem)q|=1;
 return Soft64::pack(sign,e,q);
}
inline bool operator==(Soft64 a,Soft64 b){return !a.isNan()&&!b.isNan()&&(a.bits==b.bits||(!a&&!b));}
inline bool operator!=(Soft64 a,Soft64 b){return !(a==b);}
inline bool operator<(Soft64 a,Soft64 b){
 if(a.isNan()||b.isNan()||a==b)return false;
 if(a.sign()!=b.sign())return a.sign();
 return a.sign()?a.bits>b.bits:a.bits<b.bits;
}
inline bool operator>(Soft64 a,Soft64 b){return b<a;}
inline bool operator<=(Soft64 a,Soft64 b){return a==b||a<b;}
inline bool operator>=(Soft64 a,Soft64 b){return a==b||a>b;}
inline void operator+=(LOC Soft64& a,Soft64 b){a=a+b;}
inline void operator-=(LOC Soft64& a,Soft64 b){a=a-b;}
inline void operator*=(LOC Soft64& a,Soft64 b){a=a*b;}
inline void operator/=(LOC Soft64& a,Soft64 b){a=a/b;}
inline Soft64 softSqrt(Soft64 a){
 if(a.isNan()||(a.sign()&&a))return Soft64::nan();if(!a||a.isInf())return a;
 auto x=a.unpack();if(x.e%2){x.m<<=1;x.e--;}
 // sqrt(m * 2^58) has the 56 extended significand bits.
 Bits64 hi=x.m>>6,lo=x.m<<58,q=0,rem=0;
 for(int i=55;i>=0;i--){
   int bit=2*i;Bits64 pair=bit>=64?(hi>>(bit-64))&3:(lo>>bit)&3;
   rem=(rem<<2)|pair;Bits64 trial=(q<<2)|1;
   q<<=1;if(rem>=trial){rem-=trial;q|=1;}
 }
 if(rem)q|=1;
 return Soft64::pack(false,x.e/2,q);
}
inline Soft64 softAbs(Soft64 a){return Soft64::raw(a.bits&~Soft64::signMask());}
inline Soft64 softFloor(Soft64 a){
 if(!a||!a.finite())return a;auto x=a.unpack();
 if(x.e<0)return x.sign?Soft64(-1):Soft64(0);
 if(x.e>=52)return a;
 Bits64 mask=(1ul<<(52-x.e))-1;
 if(!(a.bits&mask))return a;
 Soft64 whole=Soft64::raw(a.bits&~mask);
 return x.sign?whole-Soft64(1):whole;
}
inline bool softFinite(Soft64 a){return a.finite();}
inline Soft64 softExpm1(Soft64 x){
 if(!x.finite())return x.isNan()?x:x.sign()?Soft64(-1):x;
 // For the actual shell drag/relaxation these arguments are nonpositive.
 // The range reduction and recurrence also preserve the general sign.
 const Soft64 eighth=Soft64::raw(0x3fc0000000000000ul);
 int reductions=0;while(softAbs(x)>eighth){x=x/2;reductions++;}
 Soft64 v=1;for(int i=24;i>=2;i--)v=1+x*v/Soft64(i);
 v*=x;while(reductions-->0)v*=2+v;return v;
}
inline Soft64 softExp(Soft64 x){return 1+softExpm1(x);}
inline Soft64 softAtan2(Soft64 y,Soft64 x){
 if(x.isNan()||y.isNan())return Soft64::nan();
 const Soft64 pi=Soft64::raw(0x400921fb54442d18ul);
 const Soft64 octant=Soft64::raw(0x3fda827999fcef32ul);
 Soft64 ax=softAbs(x),ay=softAbs(y);
 if(!ay)return x.sign()?(y.sign()?-pi:pi):y;
 if(!ax)return y.sign()?-pi/2:pi/2;
 bool swap=ay>ax;Soft64 q=swap?ax/ay:ay/ax;
 bool shift=q>octant;if(shift)q=(q-1)/(q+1);
 Soft64 q2=q*q,a=0;
 for(int i=67;i>0;i-=2)a=1/Soft64(i)-a*q2;
 a*=q;if(shift)a+=pi/4;if(swap)a=pi/2-a;if(x.sign())a=pi-a;
 return y.sign()?-a:a;
}
