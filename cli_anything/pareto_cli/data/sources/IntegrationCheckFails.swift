// Extracted from Pareto/Checks/IntegrationCheck.swift of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.
class IntegrationCheckFails: ParetoCheck {
    override var UUID: String {
        "aaaaaaaa-bbbb-cccc-dddd-abcdef000002"
    }

    override var TitleON: String {
        "Unit test mock fails ON"
    }

    override var TitleOFF: String {
        "Unit test mock fails OFF"
    }

    override func checkPasses() -> Bool {
        false
    }
}
