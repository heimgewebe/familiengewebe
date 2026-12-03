import Foundation

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

enum FamilyClient {
    static func fetch(_ config: DeviceConfiguration) async throws -> SnapshotSummary {
        let url = try widgetEndpoint(config.url.absoluteString)
        let options = URLSessionConfiguration.ephemeral
        options.httpShouldSetCookies = false
        options.httpCookieStorage = nil
        options.urlCredentialStorage = nil
        options.urlCache = nil
        options.requestCachePolicy = .reloadIgnoringLocalCacheData
        options.timeoutIntervalForRequest = 8
        options.timeoutIntervalForResource = 15
        let session = URLSession(configuration: options, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: url)
        request.httpMethod = "GET"
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        let basic = Data((config.login + ":" + config.secret).utf8).base64EncodedString()
        request.setValue("Basic " + basic, forHTTPHeaderField: "Authorization")
        let (bytes, response) = try await session.bytes(for: request)
        guard let http = response as? HTTPURLResponse else { throw FamilyError.unavailable }
        if http.statusCode == 401 || http.statusCode == 403 { throw FamilyError.unauthorized }
        guard http.statusCode == 200 else { throw FamilyError.unavailable }
        var data = Data()
        let limit = 512 * 1024
        guard response.expectedContentLength <= Int64(limit) else { throw FamilyError.invalidSnapshot }
        for try await byte in bytes {
            guard data.count < limit else { throw FamilyError.invalidSnapshot }
            data.append(byte)
        }
        return try SnapshotSummary.parse(data)
    }
}
