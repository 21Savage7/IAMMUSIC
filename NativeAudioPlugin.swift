
import Foundation
import AVFoundation
import Capacitor

@objc(NativeAudioPlugin)
public class NativeAudioPlugin: CAPPlugin, CAPBridgedPlugin {

    public let identifier = "NativeAudioPlugin"
    public let jsName = "NativeAudio"

    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(
            name: "configure",
            returnType: CAPPluginReturnPromise
        )
    ]

    @objc func configure(_ call: CAPPluginCall) {
        do {
            let session = AVAudioSession.sharedInstance()

            try session.setCategory(
                .playback,
                mode: .default,
                options: []
            )

            try session.setActive(true)

            call.resolve(["configured": true])

        } catch {
            call.reject(
                "No se pudo configurar el audio",
                nil,
                error
            )
        }
    }
}
