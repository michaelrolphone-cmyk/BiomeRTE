// Private frame worker. stdin is length-prefixed JPEG or PNG. Only root-relative
// measurements, coarse color samples and caption candidates are passed to the local collector.
import Foundation
import Vision
import ImageIO

@available(macOS 14.0, *)
func observe(_ image: Data, readLabels: Bool) throws -> [String:Any] {
    let body = VNDetectHumanBodyPose3DRequest()
    let handler = VNImageRequestHandler(data: image, options: [:])
    let faces = VNDetectFaceLandmarksRequest()
    let hands = VNDetectHumanHandPoseRequest()
    hands.maximumHandCount = 2
    try handler.perform([faces,hands])
    var result:[String:Any] = [:]
    if let face=faces.results?.max(by:{$0.boundingBox.width < $1.boundingBox.width}),
       face.confidence>0.55, face.boundingBox.width>0.07, let f=face.landmarks {
        let box=face.boundingBox
        var regions:[String:[[Double]]]=[:]
        let areas:[(String,VNFaceLandmarkRegion2D?)]=[
          ("outer",f.outerLips),("inner",f.innerLips),("nose",f.nose),
          ("eyeL",f.leftEye),("eyeR",f.rightEye),("browL",f.leftEyebrow),
          ("browR",f.rightEyebrow),("pupilL",f.leftPupil),("pupilR",f.rightPupil)]
        for (key,region) in areas {
            if let points=region?.normalizedPoints {
                regions[key]=points.map{[Double($0.x),Double($0.y*box.height/box.width)]}
            }
        }
        result["face"]=regions
        result["box"]=[box.minX,box.minY,box.width,box.height]
        result["angles"]=[face.pitch?.doubleValue ?? 0,face.yaw?.doubleValue ?? 0,face.roll?.doubleValue ?? 0]
    }
    var digits:[String:[String:[Float]]]=[:]
    for hand in hands.results ?? [] {
        guard hand.chirality != .unknown, let points=try? hand.recognizedPoints(.all) else {continue}
        var landmarks:[String:[Float]]=[:]
        for (joint,pt) in points where pt.confidence>0.38 {
            landmarks[joint.rawValue.rawValue]=[Float(pt.x),Float(pt.y)]
        }
        digits[hand.chirality == .left ? "L":"R"]=landmarks
    }
    result["hands"]=digits
    if let src=CGImageSourceCreateWithData(image as CFData,nil),
       let props=CGImageSourceCopyPropertiesAtIndex(src,0,nil) as? [CFString:Any],
       let h=props[kCGImagePropertyPixelHeight] as? Int, let w=props[kCGImagePropertyPixelWidth] as? Int {
        result["aspect"]=Double(h)/Double(max(1,w))
        if readLabels, let im=CGImageSourceCreateThumbnailAtIndex(src,0,[
            kCGImageSourceCreateThumbnailFromImageAlways:true,kCGImageSourceThumbnailMaxPixelSize:128] as CFDictionary),
           let ctx=CGContext(data:nil,width:36,height:60,bitsPerComponent:8,bytesPerRow:144,
                space:CGColorSpaceCreateDeviceRGB(),bitmapInfo:CGImageAlphaInfo.noneSkipLast.rawValue) {
            ctx.draw(im,in:CGRect(x:0,y:0,width:36,height:60))
            if let data=ctx.data {result["grid"]=Data(bytes:data,count:8640).base64EncodedString()}
        }
    }
    if readLabels {
        let classify=VNClassifyImageRequest()
        let salient=VNGenerateObjectnessBasedSaliencyImageRequest()
        if (try? handler.perform([classify,salient])) != nil {
            result["labels"]=(classify.results ?? []).filter{$0.confidence>0.12}.prefix(6).map{$0.identifier}
            var objects:[[String:Any]]=[]
            for r in (salient.results?.first?.salientObjects ?? []).prefix(2) {
                let roi=r.boundingBox.intersection(CGRect(x:0,y:0,width:1,height:1))
                guard roi.width>0.1,roi.height>0.08 else {continue}
                let request=VNClassifyImageRequest()
                request.regionOfInterest=roi
                if (try? handler.perform([request])) != nil, let guess=request.results?.first,guess.confidence>0.28 {
                    objects.append(["tag":guess.identifier,"x":roi.midX,"y":roi.midY])
                }
            }
            result["objects"]=objects
            result["regions"]=(salient.results?.first?.salientObjects ?? []).prefix(4).map{r in
                [r.boundingBox.midX,r.boundingBox.midY,r.boundingBox.width,r.boundingBox.height]
            }
        }
    }
    if (try? handler.perform([body])) != nil, let pose=body.results?.first {
    let keys: [VNHumanBodyPose3DObservation.JointName] = [
        .leftHip,.rightHip,.leftShoulder,.rightShoulder,.leftElbow,.rightElbow,
        .leftWrist,.rightWrist,.leftKnee,.rightKnee,.leftAnkle,.rightAnkle,.centerHead
    ]
    let joints = try keys.map { key -> [Float] in
        let v = try pose.recognizedPoint(key).position.columns.3
        return [v.x,v.y,v.z]
    }
    result["xyz"]=joints
    result["confidence"]=pose.confidence
    }

    if readLabels {
        let text = VNRecognizeTextRequest()
        text.recognitionLevel = .fast
        text.usesLanguageCorrection = false
        text.regionOfInterest = CGRect(x:0,y:0.085,width:1,height:0.42)
        if (try? handler.perform([text])) != nil {
            result["lines"] = (text.results ?? []).prefix(12).compactMap {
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
