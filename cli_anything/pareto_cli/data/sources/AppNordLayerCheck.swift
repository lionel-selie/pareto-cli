// Extracted from Pareto/Checks/Application Updates/NordLayer.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AppNordLayerCheck: AppCheck {
    static let sharedInstance = AppNordLayerCheck()

    override var appName: String {
        "NordLayer"
    }

    override var appMarketingName: String {
        "NordLayer"
    }

    override var appBundle: String {
        "com.nordvpn.macos.teams"
    }

    override var UUID: String {
        "567eb82b-a407-5998-a620-ca8165d74852"
    }
}
