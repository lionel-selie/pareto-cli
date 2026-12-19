// Extracted from Pareto/Checks/Firewall and Sharing/MediaShare.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class MediaShareCheck: ParetoCheck {
    static let sharedInstance = MediaShareCheck()
    override var UUID: String {
        "0cd3ad3c-c41f-4291-82f8-c05dd23c0a9a"
    }

    override var TitleON: String {
        "Sharing media is off"
    }

    override var TitleOFF: String {
        "Sharing media is on"
    }

    override func checkPasses() -> Bool {
        isNotListening(withPort: 3689)
    }
}
