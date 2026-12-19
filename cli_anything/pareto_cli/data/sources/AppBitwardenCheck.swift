// Extracted from Pareto/Checks/Application Updates/Bitwarden.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AppBitwardenCheck: AppCheck {
    static let sharedInstance = AppBitwardenCheck()

    override var appName: String {
        "Bitwarden"
    }

    override var appMarketingName: String {
        "Bitwarden"
    }

    override var appBundle: String {
        "com.bitwarden.desktop"
    }

    override var UUID: String {
        "42e4fce2-b34f-5220-990a-33ba64e9ffa0"
    }
}
