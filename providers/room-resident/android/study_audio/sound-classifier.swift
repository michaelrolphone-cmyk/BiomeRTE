import Foundation
import SoundAnalysis
import CoreMedia
final class Observer: NSObject, SNResultsObserving {
 var windows = [[String:Any]]()
 var failure: String?
 func request(_ request: SNRequest, didProduce result: SNResult) {
 guard let r=result as? SNClassificationResult else{return}
 let rows=r.classifications.prefix(8).map{["label":$0.identifier,"confidence":$0.confidence] as [String:Any]}
 windows.append(["start":CMTimeGetSeconds(r.timeRange.start),"duration":CMTimeGetSeconds(r.timeRange.duration),"labels":rows])
 }
 func request(_ request: SNRequest, didFailWithError error: Error){failure=String(describing:error)}
 func requestDidComplete(_ request: SNRequest){}
}
let input=URL(fileURLWithPath:CommandLine.arguments[1])
let a=try SNAudioFileAnalyzer(url:input)
let r=try SNClassifySoundRequest(classifierIdentifier:.version1)
r.windowDuration=CMTime(seconds:1.0,preferredTimescale:1000)
let o=Observer()
try a.add(r, withObserver:o)
a.analyze()
if let failure=o.failure{ throw NSError(domain:failure,code:1)}
let output=try JSONSerialization.data(withJSONObject:["windows":o.windows])
FileHandle.standardOutput.write(output)
