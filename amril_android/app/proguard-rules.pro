# Keep JavascriptInterface bridge methods intact if minification is ever enabled
-keepclassmembers class com.amril.rover.MainActivity$AndroidBridge {
    @android.webkit.JavascriptInterface <methods>;
}
