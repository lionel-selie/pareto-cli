// Extracted from Pareto/Checks/Firewall and Sharing/FileSharingCheck.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class FileSharingCheck: ParetoCheck {
    static let sharedInstance = FileSharingCheck()
    override var UUID: String {
        "b96524e0-850b-4bb8-abc7-517051b6c14e"
    }

    override var TitleON: String {
        "Sharing files is off"
    }

    override var TitleOFF: String {
        "Sharing files is on"
    }

    override func checkPasses() -> Bool {
        isNotListening(withPort: 445)
    }
}
