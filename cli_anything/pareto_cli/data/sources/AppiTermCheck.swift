// Extracted from Pareto/Checks/Application Updates/iTerm.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AppiTermCheck: AppCheck {
    static let sharedInstance = AppiTermCheck()

    override var appName: String {
        "iTerm"
    }

    override var appMarketingName: String {
        "iTerm2"
    }

    override var appBundle: String {
        "com.googlecode.iterm2"
    }

    override var sparkleURL: String {
        "https://iterm2.com/appcasts/final_modern.xml"
    }

    override var UUID: String {
        "1a925bda-7c49-52de-a970-a84b53ea2d7b"
    }

    override var supportsRecentlyUsed: Bool {
        false
    }
}
