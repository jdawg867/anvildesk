plugins {
    id("com.android.application")
}

val m8PackagingSpike = providers.gradleProperty("anvildeskM8PackagingSpike").orNull == "true"
val m8EmulatorTests = providers.gradleProperty("anvildeskM8EmulatorTests").orNull == "true"
val m8ProductionCandidate = providers.gradleProperty("anvildeskM8ProductionCandidate").orNull == "true"
val m8CompositeJniDiagnostic = providers.gradleProperty("anvildeskM8CompositeJniDiagnostic").orNull == "true"
val m8ProcessDiagnostic = providers.gradleProperty("anvildeskM8ProcessDiagnostic").orNull == "true"
val m8ProcessDiagnosticAbiOverride = providers.gradleProperty("anvildeskM8ProcessDiagnosticAbi").orNull
val m8ProcessDiagnosticAbi = m8ProcessDiagnosticAbiOverride ?: "x86_64"
require(m8ProcessDiagnosticAbiOverride == null || m8ProcessDiagnostic) {
    "Process diagnostic ABI override requires anvildeskM8ProcessDiagnostic=true"
}
require(m8ProcessDiagnosticAbi in setOf("x86_64", "arm64-v8a")) {
    "Unsupported process diagnostic ABI: $m8ProcessDiagnosticAbi"
}
val m8ArtRegistrationDiagnostic = providers.gradleProperty("anvildeskM8ArtRegistrationDiagnostic").orNull == "true"
require(!m8ProcessDiagnostic || (!m8ArtRegistrationDiagnostic && !m8CompositeJniDiagnostic && !m8PackagingSpike && !m8ProductionCandidate && !m8EmulatorTests)) {
    "Process ownership diagnostic requires a dedicated debug test build"
}
require(!m8ArtRegistrationDiagnostic || (!m8CompositeJniDiagnostic && !m8PackagingSpike && !m8ProductionCandidate && !m8EmulatorTests)) {
    "ART registration diagnostic requires a dedicated ARM64 test-only build"
}
require(!(m8PackagingSpike && m8ProductionCandidate)) { "M8 variants are mutually exclusive" }
require(!m8CompositeJniDiagnostic || (!m8PackagingSpike && !m8ProductionCandidate && !m8EmulatorTests)) {
    "Composite JNI diagnostic requires a dedicated ARM64 test-only build"
}


val developmentKeystorePath = providers.environmentVariable("ANVILDESK_DEV_KEYSTORE").orNull
val developmentStorePassword = providers.environmentVariable("ANVILDESK_DEV_STORE_PASSWORD").orNull
val developmentKeyAlias = providers.environmentVariable("ANVILDESK_DEV_KEY_ALIAS").orNull
val developmentKeyPassword = providers.environmentVariable("ANVILDESK_DEV_KEY_PASSWORD").orNull
val developmentSigningValues = listOf(
    developmentKeystorePath,
    developmentStorePassword,
    developmentKeyAlias,
    developmentKeyPassword,
)
val developmentSigningRequested = developmentSigningValues.any { !it.isNullOrBlank() }
val developmentSigningComplete = developmentSigningValues.all { !it.isNullOrBlank() }

// This is only a transport-library packaging spike. Keep production package builds blocked
// until reviewed AnvilDesk JNI, Surface lifecycle and authenticated X11 tests exist.
if (m8ProductionCandidate) {
    error("M8 production candidate BLOCKED: functional JNI/Surface/X11 integration is not yet validated")
}

if (m8ProductionCandidate && !developmentSigningComplete) {
    error("M8 production candidate requires complete stable development signing")
}

if (developmentSigningRequested && !developmentSigningComplete) {
    error(
        "Stable development signing is only partially configured. " +
            "Set ANVILDESK_DEV_KEYSTORE, ANVILDESK_DEV_STORE_PASSWORD, " +
            "ANVILDESK_DEV_KEY_ALIAS, and ANVILDESK_DEV_KEY_PASSWORD together.",
    )
}

android {
    namespace = "io.github.jdawg867.anvildesk"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.jdawg867.anvildesk"
        minSdk = 28
        targetSdk = 36
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        versionCode = 1
        versionName = "0.1.0-dev"

        ndk {
            abiFilters += listOf(
                if (m8ProcessDiagnostic) m8ProcessDiagnosticAbi
                else if (m8EmulatorTests) "x86_64" else "arm64-v8a"
            )
        }
    }

    if (developmentSigningComplete) {
        signingConfigs {
            create("ciDevelopment") {
                storeFile = file(developmentKeystorePath!!)
                storePassword = developmentStorePassword
                keyAlias = developmentKeyAlias
                keyPassword = developmentKeyPassword
            }
        }
    }

    buildTypes {
        getByName("debug") {
            if (m8ProcessDiagnostic) {
                applicationIdSuffix = ".m8processdiag"
                versionNameSuffix = "-m8-process-diagnostic"
                // Only the ARM64 device artifact is explicitly test-only.
                // Preserve the existing hosted-emulator installation semantics.
                manifestPlaceholders["m8ProcessDiagnosticTestOnly"] =
                    (m8ProcessDiagnosticAbi == "arm64-v8a").toString()
            }
            if (m8PackagingSpike) {
                applicationIdSuffix = ".m8spike"
                versionNameSuffix = "-m8-spike"
            }
            if (m8CompositeJniDiagnostic) {
                applicationIdSuffix = ".m8jnidiag"
                versionNameSuffix = "-m8-jni-diagnostic"
            }
            if (m8ArtRegistrationDiagnostic) {
                applicationIdSuffix = ".m8artdiag"
                versionNameSuffix = "-m8-art-diagnostic"
            }
            if (developmentSigningComplete) {
                signingConfig = signingConfigs.getByName("ciDevelopment")
            }
        }
    }

    sourceSets.getByName("main").jniLibs.srcDir("build/generated/rootless-runtime/jniLibs")
    if (m8ProcessDiagnostic) {
        // Debug overlay only; neither normal nor release builds include the peers.
        sourceSets.getByName("debug").manifest.srcFile("src/m8ProcessDiagnostic/AndroidManifest.xml")
        sourceSets.getByName("debug").java.srcDir("src/m8ProcessDiagnostic/java")
        // Only the dedicated debug target's separate peers need this library.
        sourceSets.getByName("debug").jniLibs.srcDir(
            "build/generated/m8-epoch-role-diagnostic/debug/jniLibs"
        )
        sourceSets.getByName("androidTest").java.srcDir("src/m8ProcessDiagnosticTest/java")
        if (m8ProcessDiagnosticAbi == "arm64-v8a") {
            sourceSets.getByName("androidTest").manifest.srcFile(
                "src/m8ProcessDiagnosticTest/AndroidManifest.xml"
            )
        }
    }
    if (m8CompositeJniDiagnostic) {
        // Only the instrumentation APK can contain this native diagnostic.
        // Never add this path to the main source set or published APK.
        sourceSets.getByName("androidTest").jniLibs.srcDir(
            "build/generated/m8-composite-jni-diagnostic/androidTest/jniLibs"
        )
    }
    if (m8ArtRegistrationDiagnostic) {
        // JNI probe lives only inside the instrumentation APK, not the target.
        sourceSets.getByName("androidTest").jniLibs.srcDir(
            "build/generated/m8-art-registration-diagnostic/androidTest/jniLibs"
        )
    }
    if (m8PackagingSpike || m8ProductionCandidate) {
        sourceSets.getByName("main").jniLibs.srcDir("build/generated/m8-x11/jniLibs")
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
            if (m8ProcessDiagnostic) {
                keepDebugSymbols += "**/libm8_epoch_role_diag.so"
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation(project(":core:runtime"))
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.mockito:mockito-core:5.18.0")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}

