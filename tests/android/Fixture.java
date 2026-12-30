package org.example.declarationfixture;

import android.app.Activity;
import android.app.Instrumentation;
import android.os.Bundle;

/** Self-test only. Uses the platform loader and the synthetic library in this APK. */
public final class Fixture extends Instrumentation {
    private boolean guest;

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        guest = "true".equals(arguments.getString("guest"));
        start();
    }

    private static native int exercise(String cacheDirectory, boolean translated);

    @Override public void onStart() {
        Bundle result = new Bundle();
        int code = Activity.RESULT_CANCELED;
        try {
            System.loadLibrary("declaration_fixture");
            int status = exercise(getTargetContext().getCacheDir().getAbsolutePath(), guest);
            if (status == 0) {
                code = Activity.RESULT_OK;
                result.putString("fixture", "arm64-passed");
            } else {
                result.putInt("failed_mode", status - 1);
            }
        } catch (Throwable failure) {
            result.putString("fixture_error", failure.toString());
        }
        finish(code, result);
    }
}
