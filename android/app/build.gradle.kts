plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Release signing reads a keystore from outside the repo; the file is never committed.
val releaseKeystore = file(
    System.getenv("WINDMI_KEYSTORE")
        ?: "${System.getProperty("user.home")}/.windmi-android/release.jks"
)
val releasePassword = System.getenv("WINDMI_KEYSTORE_PASSWORD") ?: "windmi-android"

android {
    namespace = "com.windmi.controller"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.windmi.controller"
        minSdk = 26
        targetSdk = 34
        versionCode = 1
        versionName = "1.0"
    }

    signingConfigs {
        if (releaseKeystore.exists()) {
            create("release") {
                storeFile = releaseKeystore
                storePassword = releasePassword
                keyAlias = "windmi"
                keyPassword = releasePassword
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    testImplementation("junit:junit:4.13.2")
}
