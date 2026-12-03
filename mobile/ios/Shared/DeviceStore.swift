import Foundation
import Security

// The first explicitly shared keychain group is identical for app + extension.
// This-device-only: no synchronizable item, cloud backup, or app-group file.
enum DeviceStore {
    private static let service = "net.heimgewebe.familiengewebe.widget-device.v1"
    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: "active",
         kSecAttrSynchronizable as String: false]
    }

    static func read() -> DeviceConfiguration? {
        var request = query
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data,
              let config = try? JSONDecoder().decode(DeviceConfiguration.self, from: data),
              (try? widgetEndpoint(config.url.absoluteString)) != nil else { return nil }
        return config
    }

    static func save(_ config: DeviceConfiguration) throws {
        let data = try JSONEncoder().encode(config)
        let status = SecItemUpdate(query as CFDictionary,
                                   [kSecValueData as String: data] as CFDictionary)
        if status == errSecItemNotFound {
            var request = query
            request[kSecValueData as String] = data
            request[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            guard SecItemAdd(request as CFDictionary, nil) == errSecSuccess
            else { throw FamilyError.unavailable }
        } else if status != errSecSuccess {
            throw FamilyError.unavailable
        }
    }

    static func remove() throws {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound
        else { throw FamilyError.unavailable }
    }
}
