// Extracted from Pareto/Checks/Application Updates/Tailscale.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AppTailscaleCheck: AppCheck {
    static let sharedInstance = AppTailscaleCheck()

    override var appName: String {
        "Tailscale"
    }

    override var appMarketingName: String {
        "Tailscale"
    }

    override var appBundle: String {
        "io.tailscale.ipn.macos"
    }

    /// The standalone build (io.tailscale.ipn.macsys) updates via Sparkle; the App Store build uses the lookup API.
    override var sparkleURL: String {
        "https://pkgs.tailscale.com/stable/appcast.xml"
    }

    override var UUID: String {
        "3f70f103-2cd1-50f0-a053-5eb91c891ec8"
    }
}
