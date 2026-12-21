// Private frame worker. stdin is length-prefixed JPEG or PNG. Only root-relative
// skeleton coordinates and short candidate caption lines leave the process.
import Foundation
import Vision
import ImageIO

@available(macOS 14.0, *)
func observe(_ image: Data, readLabels: Bool) throws -> [String:Any] {
    let body = VNDetectHumanBodyPose3DRequest()
    let handler = VNImageRequestHandler(data: image, options: [:])
    try handler.perform([body])
    guard let pose = body.results?.first else { return [:] }
    let keys: [VNHumanBodyPose3DObservation.JointName] = [
        .leftHip,.rightHip,.leftShoulder,.rightShoulder,.leftElbow,.rightElbow,
        .leftWrist,.rightWrist,.leftKnee,.rightKnee,.leftAnkle,.rightAnkle,.centerHead
    ]
    let joints = try keys.map { key -> [Float] in
        let v = try pose.recognizedPoint(key).position.columns.3
        return [v.x,v.y,v.z]
    }
    var result: [String:Any] = ["xyz":joints,"confidence":pose.confidence]
    if readLabels {
        let text = VNRecognizeTextRequest()
        text.recognitionLevel = .fast
        text.usesLanguageCorrection = false
        text.regionOfInterest = CGRect(x:0,y:0.085,width:0.83,height:0.34)
        if (try? handler.perform([text])) != nil {
            result["lines"] = (text.results ?? []).prefix(8).compactMap {
                guard let v = $0.topCandidates(1).first, v.confidence > 0.5 else {return nil}
                return String(v.string.prefix(90))
            } as [String]
        }
    }
    return result
}

func readBytes(_ count: Int) -> Data? {
    var data=Data()
    while data.count<count {
        let part=FileHandle.standardInput.readData(ofLength:count-data.count)
        if part.isEmpty {return nil}
        data.append(part)
    }
    return data
}
if #available(macOS 14.0, *) {
    while let header=readBytes(5) {
        let count=header.prefix(4).reduce(0){$0*256+Int($1)}
        guard count>0, count<=5500000, let image=readBytes(count) else {break}
        autoreleasepool {
            let value=(try? observe(image,readLabels:header[4] != 0)) ?? [:]
            let json=(try? JSONSerialization.data(withJSONObject:value)) ?? Data("{}".utf8)
            FileHandle.standardOutput.write(json+Data([10]))
        }
    }
}
