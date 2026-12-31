package org.example.declarationfixture;

import android.app.Activity;
import android.app.Instrumentation;
import android.os.Bundle;
import android.os.SystemClock;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

/** Self-test only. Uses the platform loader and the synthetic library in this APK. */
public final class Fixture extends Instrumentation {
    private boolean guest;
    private boolean zygisk;

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        guest = "true".equals(arguments.getString("guest"));
        zygisk = "true".equals(arguments.getString("zygisk"));
        start();
    }

    private static native int exercise(String cacheDirectory, boolean translated);

    private static native boolean prepare();

    private void checkInstalledModule() throws Exception {
        File output = new File(getTargetContext().getFilesDir(), "dump.cs");
        if (output.exists())
            throw new IllegalStateException("Unexpected previous fixture report");
        if (!prepare())
            throw new IllegalStateException("Synthetic runtime initialization failed");
        long end = SystemClock.elapsedRealtime() + 15000;
        while (!output.exists() && SystemClock.elapsedRealtime() < end)
            Thread.sleep(100);
        if (!output.exists())
            throw new IllegalStateException("Installed module did not publish a report");
        String text = new String(Files.readAllBytes(output.toPath()), StandardCharsets.UTF_8);
        if (!text.contains("class Player") || !text.contains("Negative = -1;")
                || !text.contains("classes=2 fields=2 properties=1 methods=3")
                || !text.contains("status=complete "))
            throw new IllegalStateException("Installed module report differs from fixture");
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        int code = Activity.RESULT_CANCELED;
        try {
            System.loadLibrary("declaration_fixture");
            int status;
            if (zygisk) {
                checkInstalledModule();
                status = 0;
            } else {
                status = exercise(getTargetContext().getCacheDir().getAbsolutePath(), guest);
            }
            if (status == 0) {
                code = Activity.RESULT_OK;
                result.putString("fixture", zygisk ? "zygisk-passed" : "arm64-passed");
                if (zygisk)
                    result.putString("files_dir", getTargetContext().getFilesDir().getAbsolutePath());
            } else {
                result.putInt("failed_mode", status - 1);
            }
        } catch (Throwable failure) {
            result.putString("fixture_error", failure.toString());
        }
        finish(code, result);
    }
}
