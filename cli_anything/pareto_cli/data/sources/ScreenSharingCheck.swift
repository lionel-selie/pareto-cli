// Extracted from Pareto/Checks/Firewall and Sharing/ScreenSharing.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class ScreenSharingCheck: ParetoCheck {
    static let sharedInstance = ScreenSharingCheck()

    override var UUID: String {
        "6f696d41-d626-480a-8ac2-d386adc346bd"
    }

    override var TitleON: String {
        "Screen Sharing is off"
    }

    override var TitleOFF: String {
        "Screen Sharing is on"
    }

    override func checkPasses() -> Bool {
        isNotListening(withPort: 5900)
    }
}
