plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

// 單一真相來源：建置前自動同步共用 Python 核心（排除桌面專屬 FastAPI / Windows 排程與快取）
val sharedPythonDir = layout.buildDirectory.dir("generated/pythonShared")
val syncSharedPythonCore by tasks.registering(Sync::class) {
    from(rootProject.file("../src")) {
        into("src")
        exclude("web/**", "scheduler/**", "**/__pycache__/**", "**/*.pyc")
    }
    into(sharedPythonDir)
}

val copyDefaultThemes by tasks.registering(Copy::class) {
    from(rootProject.file("../themes.yaml"))
    into(layout.projectDirectory.dir("src/main/assets"))
    rename("themes.yaml", "default_themes.yaml")
}

android {
    namespace = "com.tw4d.tracker"
    compileSdk {
        version = release(36) {
            minorApiLevel = 1
        }
    }

    defaultConfig {
        applicationId = "com.tw4d.tracker"
        minSdk = 29
        targetSdk = 36
        versionCode = 1
        versionName = "1.0.0"

        ndk {
            // Galaxy S24 純 64-bit ARM64（如需電腦 x86_64 模擬器可加上 "x86_64"）
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        // Android 15/16（One UI 8.5）16 KB 記憶體分頁相容：強制 .so 不壓縮對齊打包
        jniLibs {
            useLegacyPackaging = false
        }
    }
}

chaquopy {
    defaultConfig {
        version = "3.12"
        // 優先讀取環境變數 PYTHON_BUILD_EXE 或 local.properties 的 python.dir，否則自動使用系統 PATH 中的 python
        val customPy = System.getenv("PYTHON_BUILD_EXE")?.takeIf { it.isNotBlank() }
        if (customPy != null) {
            buildPython(customPy)
        } else {
            buildPython("python")
        }
        pip {
            // 100% 純 Python／Chaquopy 官方 16KB 輪子，零 pandas/numpy，完美通過 Android 16 16KB 記憶體分頁檢核
            install("requests>=2.31.0")
            install("urllib3>=2.0.0")
            install("certifi")
            install("charset-normalizer")
            install("idna")
            install("PyYAML>=6.0.2")
            install("beautifulsoup4>=4.12.0")
            install("soupsieve")
        }
    }
    sourceSets {
        getByName("main") {
            srcDir("src/main/python")
            srcDir(sharedPythonDir)
        }
    }
}

tasks.configureEach {
    if (name.startsWith("merge") && name.contains("Python")) {
        dependsOn(syncSharedPythonCore)
    }
    if (name.startsWith("merge") && name.endsWith("Assets")) {
        dependsOn(copyDefaultThemes)
    }
    if (name.startsWith("generate") && name.contains("Python")) {
        dependsOn(syncSharedPythonCore)
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2026.02.00")
    implementation(composeBom)

    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.activity:activity-compose:1.10.1")

    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.animation:animation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")

    // Coroutines
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.1")

    // OkHttp（供電腦 Wi-Fi 區網高速雙向同步大檔 gzip 資料庫）
    implementation("com.squareup.okhttp3:okhttp:4.12.0")

    // WorkManager（供斷網恢復連線／開機補跑背景排程）
    implementation("androidx.work:work-runtime-ktx:2.10.0")

    debugImplementation("androidx.compose.ui:ui-tooling")
}
