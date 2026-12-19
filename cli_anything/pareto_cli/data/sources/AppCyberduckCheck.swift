// Extracted from Pareto/Checks/Application Updates/Cyberduck.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AppCyberduckCheck: AppCheck {
    static let sharedInstance = AppCyberduckCheck()

    override var appName: String {
        "Cyberduck"
    }

    override var appMarketingName: String {
        "Cyberduck"
    }

    override var appBundle: String {
        "ch.sudo.cyberduck"
    }

    override var sparkleURL: String {
        "https://version.cyberduck.io/changelog.rss"
    }

    override var UUID: String {
        "765b6f80-7a20-5d60-a8c4-013ea360c28e"
    }
}
