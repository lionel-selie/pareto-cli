// Extracted from Pareto/Checks/Signal.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class AppSignalCheck: AppCheck {
    static let sharedInstance = AppSignalCheck()

    override var appName: String {
        "Signal"
    }

    override var appMarketingName: String {
        "Signal"
    }

    override var appBundle: String {
        "org.whispersystems.signal-desktop"
    }

    override var UUID: String {
        "b621849f-c1ed-5483-ba71-a90968b1fa7b"
    }

    override func getLatestVersion(completion: @escaping (String) -> Void) {
        let url = viaEdgeCache("https://updates.signal.org/desktop/latest-mac.yml")
        let versionRegex = Regex("version: ?([\\.\\d]+)")
        os_log("Requesting %{public}s", url)

        Network.session.request(url).validate().responseString(queue: AppCheck.queue, completionHandler: { response in
            if response.error == nil {
                let yaml = response.value ?? ""
                let version = versionRegex.firstMatch(in: yaml)?.groups.first?.value ?? "0.0.0"
                os_log("%{public}s version=%{public}s", self.appBundle, version)
                completion(version)
            } else {
                os_log("%{public}s failed: %{public}s", self.appBundle, response.error.debugDescription)
                self.hasError = true
                completion("0.0.0")
            }

        })
    }
}
