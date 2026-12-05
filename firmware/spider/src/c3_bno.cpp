// Adapted from the deployed rear sensor driver (RiscRTE-System-Apps a7ce86d).
#include "c3_bno.h"
#include "c3_pins.h"
#include <Arduino.h>
#include <SPI.h>
#include <SparkFun_BNO08x_Arduino_Library.h>
#include <Update.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include <atomic>
#include <cmath>
#include <cstring>
#include <cstdio>
#include <initializer_list>

bool rearBnoSpiPending();
void rearBnoSpiDiagnostics(int32_t *out);

namespace spider {
namespace {
using namespace c3pins;
constexpr uint32_t SPI_HZ=1000000, REPORT_MS=50;
constexpr uint64_t FRESH_US=500000, LOST_US=2000000, RETRY_US=5000000;
constexpr uint64_t SESSION_RETRY_US=250000, SESSION_RETRY_COOLDOWN_US=30000000;
constexpr uint64_t RESET_US=10000, DETECT_US=500000;
constexpr size_t COMMAND_DEPTH=4;
SPIClass sensorSpi(FSPI);
BNO08x imu;
QueueHandle_t commands=nullptr;
std::atomic<bool> workerReady{false};
std::atomic<uint32_t> nextCommand{0};
bool started=false, pinsReady=false, spiStarted=false, sessionStarted=false;
bool sessionProvidedRotation=false;
bool hadWorkingSession = false;
enum class Phase { Backoff, ResetLow, WaitReady, Running };
Phase phase=Phase::Backoff;
uint64_t nextAction=0, lastEvent=0;
struct Report {
    uint64_t observed=0;
    uint32_t sequence=0;
    uint8_t accuracy=0;
    float x=0,y=0,z=0,w=0,radians=0;
};
struct Command {
    char op[24]={};
    char id[64]={};
    bool zAxis=false;
};
struct CommandResult {
    char op[24]={};
    char id[64]={};
    const char *state="none";
    const char *error=nullptr;
    uint64_t completed=0;
};
struct Snapshot {
    bool present=false, ready=false;
    const char *state="starting";
    const char *error=nullptr;
    uint32_t attempts=0, errors=0, resets=0, sequence=0;
    const char *lastFailure=nullptr;
    uint64_t lastFailureUs=0, lastRetryUs=0, lastFastRetryUs=0;
    uint32_t product=0;
    uint8_t swMajor=0,swMinor=0;
    uint16_t swPatch=0;
    int32_t spiDiagnostic[11]={};
    Report quaternion, accel, gyro, mag;
    CommandResult command;
} current, published;
portMUX_TYPE snapshotLock=portMUX_INITIALIZER_UNLOCKED;
uint64_t nowUs(){return static_cast<uint64_t>(esp_timer_get_time());}
bool fresh(uint64_t at,const Report &r){return r.observed && at>=r.observed && at-r.observed<=FRESH_US;}
bool isPaused(){return Update.isRunning();}
void publish(){
    rearBnoSpiDiagnostics(current.spiDiagnostic);
    portENTER_CRITICAL(&snapshotLock);
    published=current;
    portEXIT_CRITICAL(&snapshotLock);
}
Snapshot snapshot(){
    Snapshot result;
    portENTER_CRITICAL(&snapshotLock);
    result=published;
    portEXIT_CRITICAL(&snapshotLock);
    return result;
}
void invalidate(){
    current.quaternion.observed=0;current.accel.observed=0;
    current.gyro.observed=0;current.mag.observed=0;
}
void closeSession(){
    // The pinned SH2 patch permits closing a partially opened session.
    if(sessionStarted){sh2_close();sessionStarted=false;}
    if(spiStarted){sensorSpi.end();spiStarted=false;}
    sessionProvidedRotation=false;
    digitalWrite(imuCs,HIGH);
}
void fail(const char *reason,bool countError=true,uint64_t retryUs=RETRY_US){
    closeSession();
    current.present=false;current.ready=false;
    current.state="unavailable";current.error=reason;
    if(countError)++current.errors;
    invalidate();
    current.lastFailure=reason;current.lastFailureUs=nowUs();current.lastRetryUs=retryUs;
    phase=Phase::Backoff;nextAction=current.lastFailureUs+retryUs;
    publish();
}
void recoverSession(const char *reason){
    const uint64_t now=nowUs();
    // An identified module which supplied rotation reports can be redetected
    // promptly once. A missing or repeatedly failing module retains backoff.
    const bool retrySoon=current.product && sessionProvidedRotation &&
        (!current.lastFastRetryUs || now-current.lastFastRetryUs>=SESSION_RETRY_COOLDOWN_US);
    if(retrySoon)current.lastFastRetryUs=now;
    fail(reason,true,retrySoon?SESSION_RETRY_US:RETRY_US);
}
// Decode every SH2 report, including multiple reports in one SHTP packet.
// The wrapper's getSensorEvent() exposes only the last report; do not use it here.
void onSensor(void *,sh2_SensorEvent_t *event){
    if(isPaused())return;
    sh2_SensorValue_t v{};
    if(sh2_decodeSensorEvent(&v,event)!=SH2_OK){++current.errors;return;}
    Report *r=nullptr;
    float x=0,y=0,z=0,w=0,radians=0;
    switch(v.sensorId){
    case SH2_ROTATION_VECTOR:
        r=&current.quaternion;x=v.un.rotationVector.i;y=v.un.rotationVector.j;
        z=v.un.rotationVector.k;w=v.un.rotationVector.real;radians=v.un.rotationVector.accuracy;break;
    case SH2_ACCELEROMETER:
        r=&current.accel;x=v.un.accelerometer.x;y=v.un.accelerometer.y;z=v.un.accelerometer.z;break;
    case SH2_GYROSCOPE_CALIBRATED:
        r=&current.gyro;x=v.un.gyroscope.x;y=v.un.gyroscope.y;z=v.un.gyroscope.z;break;
    case SH2_MAGNETIC_FIELD_CALIBRATED:
        r=&current.mag;x=v.un.magneticField.x;y=v.un.magneticField.y;z=v.un.magneticField.z;break;
    default:return;
    }
    if(!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(z)||
       !std::isfinite(w)||!std::isfinite(radians)){
        r->observed=0;++current.errors;return;
    }
    r->x=x;r->y=y;r->z=z;r->w=w;r->radians=radians;r->accuracy=v.status;
    r->observed=nowUs();++r->sequence;++current.sequence;lastEvent=r->observed;
    if(v.sensorId==SH2_ROTATION_VECTOR)sessionProvidedRotation=true;
}
bool reports(){
    // Each call is confined to the worker. The pinned SH2 patch bounds absent replies.
    return !isPaused() && imu.enableRotationVector(REPORT_MS) &&
           !isPaused() && imu.enableAccelerometer(REPORT_MS) &&
           !isPaused() && imu.enableGyro(REPORT_MS) &&
           !isPaused() && imu.enableMagnetometer(REPORT_MS);
}
void commandResult(const Command &cmd,bool ok,const char *error){
    memcpy(current.command.op,cmd.op,sizeof(cmd.op));
    memcpy(current.command.id,cmd.id,sizeof(cmd.id));
    current.command.state=ok?"completed":"failed";
    current.command.error=error;current.command.completed=nowUs();
    publish();
}
void runCommand(const Command &cmd){
    if(!current.ready || isPaused()){
        commandResult(cmd,false,isPaused()?"paused":"not_ready");return;
    }
    bool ok=false;
    if(!strcmp(cmd.op,"calibrate_all"))ok=imu.setCalibrationConfig(7);
    else if(!strcmp(cmd.op,"calibrate_accel"))ok=imu.setCalibrationConfig(1);
    else if(!strcmp(cmd.op,"calibrate_gyro"))ok=imu.setCalibrationConfig(2);
    else if(!strcmp(cmd.op,"calibrate_mag"))ok=imu.setCalibrationConfig(4);
    else if(!strcmp(cmd.op,"end_calibration"))ok=imu.setCalibrationConfig(0);
    else if(!strcmp(cmd.op,"save_calibration"))ok=imu.saveCalibration();
    else if(!strcmp(cmd.op,"tare_now"))ok=imu.tareNow(cmd.zAxis);
    else if(!strcmp(cmd.op,"save_tare"))ok=imu.saveTare();
    else if(!strcmp(cmd.op,"clear_tare"))ok=imu.clearTare();
    commandResult(cmd,ok,ok?nullptr:"sensor_command_failed");
    if(!ok)fail("sensor_command_failed");
}
// One worker iteration is separately exercised by the host boundary tests.
void workerStep(){
    if(isPaused()){
        // Never start another sensor operation while OTA has requested pause.
        invalidate();publish();return;
    }
    if(!pinsReady){
        pinMode(imuInt,INPUT_PULLUP);
        pinMode(imuCs,OUTPUT);digitalWrite(imuCs,HIGH);
        pinMode(imuReset,OUTPUT);digitalWrite(imuReset,HIGH);
        pinsReady=true;
    }
    const uint64_t now=nowUs();
    if(phase==Phase::Backoff){
        // Drain accepted work that lost its device before execution.
        Command cmd;
        if(commands && xQueueReceive(commands,&cmd,0)==pdTRUE)commandResult(cmd,false,"not_ready");
        if(now<nextAction)return;
        ++current.attempts;current.state="detecting";current.error=nullptr;
        digitalWrite(imuReset,LOW);
        // Establish the mode-3 idle clock with CS high before releasing sensor reset.
        sensorSpi.begin(imuSck,imuMiso,imuMosi,imuCs);
        spiStarted=true;
        sensorSpi.beginTransaction(SPISettings(SPI_HZ,MSBFIRST,SPI_MODE3));
        sensorSpi.transfer(uint8_t(0));
        sensorSpi.endTransaction();
        phase=Phase::ResetLow;nextAction=nowUs()+RESET_US;
        publish();return;
    }
    if(phase==Phase::ResetLow){
        if(now<nextAction)return;
        digitalWrite(imuReset,HIGH);phase=Phase::WaitReady;nextAction=now+DETECT_US;return;
    }
    if(phase==Phase::WaitReady){
        // With no module the pulled-up INT stays high and CS stays inactive.
        if(digitalRead(imuInt)!=LOW){
            if(now>=nextAction)fail("not_detected",false);
            return;
        }
        current.state="initializing";publish();
        sessionStarted=true;
        if(!imu.beginSPI(imuCs,imuInt,imuReset,SPI_HZ,sensorSpi)){
            fail("initialization_failed");return;
        }
        // Install before report configuration can dispatch a sensor event.
        sh2_setSensorCallback(onSensor,nullptr);
        imu.wasReset();
        if(isPaused()){fail("paused",false);return;}
        // Resetting and reopening the chip establishes a new attitude reference.
        if (hadWorkingSession) ++current.resets;
        current.present=true;
        if(imu.prodIds.numEntries){
            current.product=imu.prodIds.entry[0].swPartNumber;
            current.swMajor=imu.prodIds.entry[0].swVersionMajor;
            current.swMinor=imu.prodIds.entry[0].swVersionMinor;
            current.swPatch=imu.prodIds.entry[0].swVersionPatch;
        }
        if(!reports()){fail(isPaused()?"paused":"report_configuration_failed");return;}
        current.ready=true;current.state="ready";current.error=nullptr;
        hadWorkingSession=true;lastEvent=nowUs();phase=Phase::Running;publish();return;
    }
    // Service first so a reset notification invalidates this same published snapshot.
    bool reset=imu.wasReset();
    if(!reset && (digitalRead(imuInt)==LOW || rearBnoSpiPending())){
        imu.serviceBus();reset=imu.wasReset();
    }
    // A reset requires fresh reports; old values must not bridge sensor sessions.
    if(reset){
        ++current.resets;invalidate();
        current.ready=false;current.state="reconfiguring";publish();
        if(!reports()){recoverSession("report_configuration_failed");return;}
        current.ready=true;current.state="ready";lastEvent=nowUs();
    }
    if(nowUs()-lastEvent>LOST_US){recoverSession("data_timeout");return;}
    // onSensor may have seen multiple different report types.
    publish();
    if(isPaused())return;
    Command cmd;
    if(commands && xQueueReceive(commands,&cmd,0)==pdTRUE)runCommand(cmd);
}
void worker(void *){
    for(;;){
        workerStep();
        // Sample the first attention pulse promptly after releasing reset.
        const uint32_t waitMs=phase==Phase::WaitReady?1:(phase==Phase::Running?2:20);
        vTaskDelay(pdMS_TO_TICKS(waitMs));
    }
}
void writeReport(JsonObject out,const Report &r,uint64_t at,bool available,bool quaternion=false){
    const bool valid=available && fresh(at,r);
    out["valid"]=valid;out["sequence"]=r.sequence;
    out["observed_monotonic_us"]=r.observed?r.observed:0;
    if(r.observed && at>=r.observed)out["age_ms"]=(at-r.observed)/1000;
    else out["age_ms"]=nullptr;
    if(!valid)return;
    out["accuracy"]=r.accuracy;
    if(quaternion){
        out["i"]=r.x;out["j"]=r.y;out["k"]=r.z;out["real"]=r.w;
        out["accuracy_rad"]=r.radians;
    }else{out["x"]=r.x;out["y"]=r.y;out["z"]=r.z;}
}
bool knownCommand(const char *op){
    for(const char *name:{"calibrate_all","calibrate_accel","calibrate_gyro","calibrate_mag",
                         "end_calibration","save_calibration","tare_now","save_tare","clear_tare"})
        if(!strcmp(op,name))return true;
    return false;
}
}
static void writeSnapshot(JsonObject out,uint64_t at,const Snapshot &s){
    const bool halted=isPaused();
    const bool available=workerReady.load() && s.ready && !halted;
    out["schema"]="rover.bno085.v1";out["module"]="GY-BNO08x";out["optional"]=true;
    out["interface"]="spi";out["spi_hz"]=SPI_HZ;out["report_interval_ms"]=REPORT_MS;
    out["worker_ready"]=workerReady.load();out["present"]=s.present;
    out["ready"]=available;out["paused"]=halted;
    out["report"]="SH2_ROTATION_VECTOR";
    out["state"]=halted?"paused":s.state;out["error"]=s.error;
    out["valid"]=available && fresh(at,s.quaternion);
    out["initialization_attempts"]=s.attempts;out["errors"]=s.errors;
    out["resets"]=s.resets;out["sequence"]=s.sequence;out["retry_interval_ms"]=RETRY_US/1000;
    out["timestamp_semantics"]="host_receipt_esp_timer_per_report";
    out["coordinate_frame"]="sensor_body_unmounted";
    out["esp_calibration_backup_supported"]=false;
    out["calibration_storage"]="sensor_flash_on_explicit_save";
    JsonObject pins=out["pins"].to<JsonObject>();
    pins["sck"]=imuSck;pins["mosi"]=imuMosi;pins["miso"]=imuMiso;
    pins["cs"]=imuCs;pins["int"]=imuInt;pins["rst"]=imuReset;
    JsonObject spi=out["spi_startup"].to<JsonObject>();
    const char *fields[]={"sh2_open_status","product_id_status","rx_transactions",
        "last_rx_size","read_frames","write_wait_int","write_transactions","duplex_frames",
        "first_header_le","first_payload_byte","startup_rotation_status"};
    for(unsigned i=0;i<sizeof(fields)/sizeof(fields[0]);++i) spi[fields[i]]=s.spiDiagnostic[i];
    if(s.product){
        JsonObject product=out["product"].to<JsonObject>();
        product["part_number"]=s.product;product["sw_major"]=s.swMajor;
        product["sw_minor"]=s.swMinor;product["sw_patch"]=s.swPatch;
    }
    writeReport(out["quaternion"].to<JsonObject>(),s.quaternion,at,available,true);
    writeReport(out["accel_ms2"].to<JsonObject>(),s.accel,at,available);
    writeReport(out["gyro_rads"].to<JsonObject>(),s.gyro,at,available);
    writeReport(out["mag_uT"].to<JsonObject>(),s.mag,at,available);
    JsonObject result=out["last_command"].to<JsonObject>();
    result["command_id"]=String(s.command.id);result["op"]=String(s.command.op);
    result["state"]=s.command.state;result["error"]=s.command.error;
    result["completed_monotonic_us"]=s.command.completed;
}
void writeC3BnoSnapshot(JsonObject out, int64_t captureUs) {
    const Snapshot sample = snapshot();
    writeSnapshot(out, captureUs, sample);
    out["last_failure_reason"] = sample.lastFailure;
    out["last_failure_monotonic_us"] = sample.lastFailureUs;
    out["last_retry_delay_ms"] = sample.lastRetryUs / 1000;
}

void appendC3Bno(JsonDocument& packet, int64_t captureUs) {
    writeSnapshot(packet["bno"].to<JsonObject>(), captureUs, snapshot());
}

void handleC3BnoCommand(JsonObjectConst input, JsonObject reply){
    const char *op=input["op"]|"";
    reply["schema"]="rover.bno085.cmd.v1";reply["op"]=String(op);reply["accepted"]=false;
    const char *error=nullptr;
    if(!knownCommand(op))error="unknown_op";
    else if(isPaused())error="paused";
    else if(!workerReady.load() || !snapshot().ready)error="not_ready";
    const char *id=input["command_id"]|"";
    if(strlen(id)>=sizeof(Command{}.id))error="command_id_too_long";
    if(error){reply["error"]=error;return;}
    Command cmd;
    snprintf(cmd.op,sizeof(cmd.op),"%s",op);
    if(*id)snprintf(cmd.id,sizeof(cmd.id),"%s",id);
    else snprintf(cmd.id,sizeof(cmd.id),"bno-%lu",static_cast<unsigned long>(++nextCommand));
    cmd.zAxis=input["z_axis"]|false;
    if(!commands || xQueueSend(commands,&cmd,0)!=pdTRUE){reply["error"]="queue_full";return;}
    reply["accepted"]=true;reply["state"]="queued";reply["command_id"]=String(cmd.id);
    return;
}
bool startC3Bno() {
    if (started) return workerReady.load();
    started = true;
    commands = xQueueCreate(COMMAND_DEPTH, sizeof(Command));
    workerReady = commands && xTaskCreate(worker, "c3-bno", 6144, nullptr, 1, nullptr) == pdPASS;
    if (!workerReady.load()) {
        if (commands) vQueueDelete(commands);
        commands = nullptr;
        current.state = "unavailable";
        current.error = "worker_unavailable";
        publish();
    }
    return workerReady.load();
}
}  // namespace spider
