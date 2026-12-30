package dev.fletanim.wallpaper;

import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;

/** One writer (the preview) and independent readers in the wallpaper service. */
final class PlaybackOptions {
    static final int[] SPEEDS = {50, 75, 100, 125, 150, 200};
    static final int[] RATES = {15, 24, 30};
    private static final String NAME = "wallpaper-playback";
    final int speed;
    final int fps;
    final boolean saver;
    final boolean paused;
    final String motion;

    // Accessed only by the GL thread. Avoid a battery service call every frame.
    private long nextCheck;
    private boolean limited;

    PlaybackOptions(int speed, int fps, boolean saver, boolean paused, String motion) {
        this.speed = speed;
        this.fps = fps;
        this.saver = saver;
        this.paused = paused;
        this.motion = motion;
    }

    static int index(int[] values, int value) {
        for (int n = 0; n < values.length; n++) if (values[n] == value) return n;
        return -1;
    }

    static PlaybackOptions load(Context context) {
        File file = new File(context.getFilesDir(), NAME);
        if (file.isFile() && file.length() >= 4 && file.length() <= 4096) {
            try {
                byte[] data = Files.readAllBytes(file.toPath());
                if (data.length >= 4 && data[0] == 1 && index(SPEEDS, data[1] & 255) >= 0
                        && index(RATES, data[2]) >= 0 && (data[3] & ~3) == 0) {
                    return new PlaybackOptions(data[1] & 255, data[2], (data[3] & 1) != 0, (data[3] & 2) != 0,
                            new String(data, 4, data.length - 4, StandardCharsets.UTF_8));
                }
            } catch (IOException error) {
                Log.w("FletAnim", "Cannot read wallpaper playback settings", error);
            }
        }
        return new PlaybackOptions(100, 24, false, false, "");
    }

    void save(Context context) throws IOException {
        File file = new File(context.getFilesDir(), NAME);
        File temp = new File(context.getFilesDir(), NAME + ".tmp");
        int flags = (saver ? 1 : 0) | (paused ? 2 : 0);
        byte[] key = motion.getBytes(StandardCharsets.UTF_8);
        byte[] data = new byte[4 + key.length];
        data[0] = 1;
        data[1] = (byte) speed;
        data[2] = (byte) fps;
        data[3] = (byte) flags;
        System.arraycopy(key, 0, data, 4, key.length);
        Files.write(temp.toPath(), data);
        Files.move(temp.toPath(), file.toPath(), StandardCopyOption.REPLACE_EXISTING,
                StandardCopyOption.ATOMIC_MOVE);
    }

    private static boolean onBattery(Context context) {
        // isCharging() can lag behind a reconnected cable, especially at full charge.
        // Read the latest power-source snapshot without registering a receiver.
        Intent state = context.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (state != null && state.hasExtra(BatteryManager.EXTRA_PLUGGED)) {
            return state.getBooleanExtra(BatteryManager.EXTRA_PRESENT, true)
                    && state.getIntExtra(BatteryManager.EXTRA_PLUGGED, -1) == 0;
        }
        BatteryManager battery = context.getSystemService(BatteryManager.class);
        return battery != null && !battery.isCharging();
    }

    int delay(Context context) {
        if (saver && SystemClock.uptimeMillis() >= nextCheck) {
            nextCheck = SystemClock.uptimeMillis() + 5000;
            try {
                PowerManager power = context.getSystemService(PowerManager.class);
                limited = (power != null && power.isPowerSaveMode()) || onBattery(context);
            } catch (RuntimeException unavailable) {
                limited = false;
            }
        }
        return Math.round(1000f / (limited ? 15 : fps));
    }
}
