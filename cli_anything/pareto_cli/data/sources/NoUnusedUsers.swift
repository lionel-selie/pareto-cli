// Extracted from Pareto/Checks/Access Security/NoUnusedUsers.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class NoUnusedUsers: ParetoCheck {
    static let sharedInstance = NoUnusedUsers()

    override var UUID: String {
        "c6559a48-c7ad-450b-a9eb-765f031ef49e"
    }

    override var TitleON: String {
        "No unused user accounts are present"
    }

    override var TitleOFF: String {
        "Unused user accounts are present"
    }

    // MARK: - User status enum

    enum UserStatus {
        case pass(reason: String)
        case fail(reason: String)
    }

    // MARK: - Public computed properties

    /// Get all users with their statuses
    var allUserStatuses: [(user: String, status: UserStatus)] {
        Self.localUserShortNames()
            .sorted()
            .map { user in (user: user, status: getUserStatus(user)) }
    }

    /// All failing (unused) accounts
    var unusedAccounts: [String] {
        allUserStatuses
            .compactMap { userStatus in
                if case .fail = userStatus.status {
                    return userStatus.user
                }
                return nil
            }
    }

    override var details: String {
        let statuses = allUserStatuses

        guard !statuses.isEmpty else {
            return "No user accounts found"
        }

        return statuses.map { userStatus in
            switch userStatus.status {
            case let .pass(reason):
                "* [PASS] \(userStatus.user): \(reason)"
            case let .fail(reason):
                "* [FAIL] \(userStatus.user): \(reason)"
            }
        }.joined(separator: "\n")
    }

    // MARK: - Check logic

    override func checkPasses() -> Bool {
        // Check passes if there are no failing accounts
        unusedAccounts.isEmpty
    }

    /// Keeps only accounts that exist in the local directory node. On directory-bound
    /// Macs getpwent() also returns users opendirectoryd cached from unrelated lookups,
    /// which were never provisioned on the device.
    /// https://github.com/ParetoSecurity/pareto-mac/issues/297
    static func provisionedUsers(_ users: [String], provisioned: Set<String>) -> [String] {
        // An empty local node means the lookup failed; keep the unfiltered list so
        // the check does not silently pass.
        guard !provisioned.isEmpty else { return users }

        return users.filter { provisioned.contains($0) }
    }
}
