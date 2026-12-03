// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "FamilyShared",
    platforms: [.macOS(.v13), .iOS(.v17)],
    products: [.library(name: "FamilyShared", targets: ["FamilyShared"])],
    targets: [
        .target(name: "FamilyShared", path: "Shared"),
        .testTarget(name: "FamilySharedTests", dependencies: ["FamilyShared"], path: "Tests")
    ]
)
