// Extracted from Pareto/Checks/macOS Updates/AutoUpdateCheck.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AutoUpdateCheck: ParetoCheck {
    static let sharedInstance = AutoUpdateCheck()
    override var UUID: String {
        "dba1dea4-8c96-4b33-95f4-63d68bd0387e"
    }

    override var TitleON: String {
        "macOS updates are automatic"
    }

    override var TitleOFF: String {
        "macOS updates are not automatic"
    }

    override func checkPasses() -> Bool {
        let path = "/Library/Preferences/com.apple.SoftwareUpdate"
        if let enabled = readDefaultsNative(path: path, key: "AutomaticallyInstallMacOSUpdates") {
            os_log("AutomaticallyInstallMacOSUpdates, status %{public}s", log: Log.check, enabled)
            return enabled == "1"
        }
        // can also be missing if it never changed, but defaults to true
        return true
    }
}
