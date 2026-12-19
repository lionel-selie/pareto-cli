// Extracted from Pareto/Checks/Firewall and Sharing/AirPlay.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AirPlayCheck: ParetoCheck {
    static let sharedInstance = AirPlayCheck()
    override var UUID: String {
        "0cd3ad3c-c41f-4291-82f8-c05dd23c0a9b"
    }

    override var TitleON: String {
        "AirPlay receiver is off"
    }

    override var TitleOFF: String {
        "AirPlay receiver is on"
    }

    override func checkPasses() -> Bool {
        isNotListening(withCommand: "ControlCenter", withPort: 5000) && isNotListening(withCommand: "ControlCenter", withPort: 7000)
    }
}
