import java.io.File
import java.nio.file.Files
import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}
// The repository never contains a release key or its passwords. Debug builds
// keep the ordinary Android debug signing path and need no release material.
val signingVariable = "FAMILIENGEWEBE_ANDROID_SIGNING_FILE"
val repositoryRoot = rootProject.projectDir.resolve("../..").canonicalFile.toPath()

fun privateSigningFile(path: String): File {
    val requested = File(path)
    require(requested.isAbsolute) { "Android signing files require absolute paths" }
    val file = requested.canonicalFile
    require(file.isFile && !file.toPath().startsWith(repositoryRoot)) {
        "Android signing files must exist outside the repository"
    }
    val permissions = Files.getPosixFilePermissions(file.toPath())
    require(permissions.none { it.name.startsWith("GROUP_") || it.name.startsWith("OTHERS_") }) {
        "Android signing files must not be accessible to group or other users"
    }
    return file
}

val releaseCredentials = providers.environmentVariable(signingVariable).orNull?.let { path ->
    Properties().apply {
        privateSigningFile(path).inputStream().use { load(it) }
        val required = setOf("storeFile", "storePassword", "keyAlias", "keyPassword")
        require(stringPropertyNames() == required && required.all { !getProperty(it).isNullOrBlank() }) {
            "Android signing properties are incomplete or contain unexpected fields"
        }
    }
}
val releaseKeyStore = releaseCredentials?.let { privateSigningFile(it.getProperty("storeFile")) }
val hasReleaseSigning = releaseCredentials != null && releaseKeyStore != null

android {
    namespace = "net.heimgewebe.familiengewebe"
    compileSdk = 35
    defaultConfig {
        applicationId = "net.heimgewebe.familiengewebe"
        minSdk = 26
        targetSdk = 35
        versionCode = 8
        versionName = "0.7.0"
    }
    signingConfigs {
        if (releaseCredentials != null && releaseKeyStore != null) {
            create("localRelease") {
                storeFile = releaseKeyStore
                storePassword = releaseCredentials.getProperty("storePassword")
                keyAlias = releaseCredentials.getProperty("keyAlias")
                keyPassword = releaseCredentials.getProperty("keyPassword")
            }
        }
    }
    buildTypes {
        getByName("release") {
            signingConfig = signingConfigs.findByName("localRelease")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true }
    testOptions {
        unitTests.isIncludeAndroidResources = true
        // Real text measurement instead of Robolectric's placeholder.
        unitTests.all { it.systemProperty("robolectric.graphicsMode", "NATIVE") }
    }
}
// Never accidentally publish an unsigned APK under the release build type.
tasks.matching { it.name == "preReleaseBuild" }.configureEach {
    doFirst {
        check(hasReleaseSigning) {
            "Release signing requires FAMILIENGEWEBE_ANDROID_SIGNING_FILE"
        }
    }
}

dependencies {
    implementation("androidx.glance:glance-appwidget:1.1.1")
    implementation("androidx.work:work-runtime-ktx:2.10.1")
    implementation("androidx.compose.runtime:runtime:1.7.8")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250107")
    testImplementation("org.robolectric:robolectric:4.14.1")
}
