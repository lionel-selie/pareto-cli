// Extracted from Pareto/Checks/Firewall and Sharing/RemoteLogin.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class RemoteLoginCheck: ParetoCheck {
    static let sharedInstance = RemoteLoginCheck()
    override var UUID: String {
        "4ced961d-7cfc-4e7b-8f80-195f6379446e"
    }

    override var TitleON: String {
        "Remote Login is off"
    }

    override var TitleOFF: String {
        "Remote Login is on"
    }

    override func checkPasses() -> Bool {
        isNotListening(withPort: 22)
    }
}
