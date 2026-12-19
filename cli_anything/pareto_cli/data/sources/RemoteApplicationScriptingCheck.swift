// Extracted from Pareto/Checks/Firewall and Sharing/RemoteApplicationScripting.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class RemoteApplicationScriptingCheck: ParetoCheck {
    static let sharedInstance = RemoteApplicationScriptingCheck()

    override var UUID: String {
        "9be07305-1f70-4062-8901-a82f3e185658"
    }

    override var TitleON: String {
        "Remote Application Scripting is off"
    }

    override var TitleOFF: String {
        "Remote Application Scripting is on"
    }

    override func checkPasses() -> Bool {
        isNotListening(withPort: 3031)
    }
}
