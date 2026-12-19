// Extracted from Pareto/Checks/Application Updates/Slack.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AppSlackCheck: AppCheck {
    static let sharedInstance = AppSlackCheck()

    override var appName: String {
        "Slack"
    }

    override var appMarketingName: String {
        "Slack"
    }

    override var appBundle: String {
        "com.tinyspeck.slackmacgap"
    }

    override var UUID: String {
        "9894a05b-964d-5c19-bef7-53112207d271"
    }

    override func getLatestVersion(completion: @escaping (String) -> Void) {
        // If installed from the app store, assume it's managed via releases API
        getLatestVersionAppStore(completion: completion)
    }
}
