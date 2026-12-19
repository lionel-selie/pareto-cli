// Extracted from Pareto/Checks/Firewall and Sharing/RemoteManagment.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class RemoteManagementCheck: ParetoCheck {
    static let sharedInstance = RemoteManagementCheck()

    override var UUID: String {
        "05423213-50e7-4535-ac88-60cc21626378"
    }

    override var TitleON: String {
        "Remote Management is off"
    }

    override var TitleOFF: String {
        "Remote Management is on"
    }

    override func checkPasses() -> Bool {
        isNotListening(withPort: 3283)
    }
}
