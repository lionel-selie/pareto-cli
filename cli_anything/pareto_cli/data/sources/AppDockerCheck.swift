// Extracted from Pareto/Checks/Application Updates/Docker.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AppDockerCheck: AppCheck {
    static let sharedInstance = AppDockerCheck()

    override var appName: String {
        "Docker"
    }

    override var appMarketingName: String {
        "Docker"
    }

    override var appBundle: String {
        "com.docker.docker"
    }

    override var sparkleURL: String {
        "https://desktop.docker.com/mac/main/arm64/appcast.xml"
    }

    override var UUID: String {
        "ee11fe36-a372-5cba-a1b4-151748fc2fa7"
    }
}
