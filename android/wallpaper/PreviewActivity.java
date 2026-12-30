package dev.fletanim.wallpaper;

import android.app.AlertDialog;
import android.content.Context;
import android.content.res.Configuration;
import android.content.res.Resources;
import android.net.Uri;
import android.os.Bundle;
import android.view.ContextThemeWrapper;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.Spinner;
import android.widget.Toast;
import java.io.File;
import java.text.NumberFormat;
import java.util.Locale;

/** Only the editor may open this activity. The native player owns the model after validation. */
public final class PreviewActivity extends MainActivity {
    private File incoming;
    private Context localized;

    @Override public Resources getResources() {
        return localized != null ? localized.getResources() : super.getResources();
    }

    @Override public void setContentView(int layout) {
        // XML attributes use the inflater's theme, which Android created
        // before onCreate and therefore in the system language.
        if (localized == null) super.setContentView(layout);
        else super.setContentView(getLayoutInflater().cloneInContext(localized).inflate(layout, null));
    }

    @Override protected void onCreate(Bundle state) {
        String language = getIntent().getStringExtra("language");
        if ("en".equals(language) || "zh".equals(language) || "ja".equals(language)) {
            Configuration config = new Configuration(getResources().getConfiguration());
            config.setLocale(Locale.forLanguageTag(language));
            localized = new ContextThemeWrapper(createConfigurationContext(config), R.style.AppTheme);
        }
        super.onCreate(state);
        // FletAnim 0.9.0 gives a ScrollView in portrait and a LinearLayout in
        // landscape the same ID. Restore the sliders, never this root's state.
        findViewById(R.id.root).setSaveEnabled(false);
        findViewById(R.id.play_options).setOnClickListener(view -> playOptions());
        displayOptions(true);
        findViewById(R.id.play_options).setEnabled(false);
        String id = getIntent().getStringExtra("preview");
        if (id != null && id.matches("[0-9a-f]{32}")) {
            File model = new File(getCacheDir(), "preview-" + id + ".zip");
            if (model.isFile()) {
                incoming = model;
                select(Uri.fromFile(model));
            }
        }
    }

    @Override protected void select(Uri uri) {
        findViewById(R.id.play_options).setEnabled(false);
        super.select(uri);
    }

    private String speedLabel(int percent) {
        return NumberFormat.getNumberInstance(getResources().getConfiguration().getLocales().get(0))
                .format(percent / 100.0) + "×";
    }

    private void displayOptions(boolean saved) {
        if (isFinishing() || isDestroyed()) return;
        PlaybackOptions options = player.options();
        Button button = findViewById(R.id.play_options);
        String info = options.paused ? getString(R.string.play_paused)
                : speedLabel(options.speed) + " · " + options.fps + " fps";
        button.setText(getString(R.string.play_options) + " · " + info);
        button.setEnabled(true);
        if (!saved) Toast.makeText(this, R.string.play_failed, Toast.LENGTH_LONG).show();
    }

    private void choices(Spinner spinner, int[] values, int selected) {
        String[] labels = new String[values.length];
        for (int i = 0; i < values.length; i++) {
            labels[i] = spinner.getId() == R.id.speed ? speedLabel(values[i]) : values[i] + " fps";
        }
        choices(spinner, labels, PlaybackOptions.index(values, selected));
    }

    private void choices(Spinner spinner, String[] labels, int index) {
        ArrayAdapter<String> adapter = new ArrayAdapter<>(spinner.getContext(),
                android.R.layout.simple_spinner_item, labels);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spinner.setAdapter(adapter);
        spinner.setSelection(index);
    }

    private void playOptions() {
        Context context = localized == null ? this : localized;
        View content = getLayoutInflater().cloneInContext(context).inflate(R.layout.playback, null);
        MotionCatalog motions = player.motions();
        Spinner motion = content.findViewById(R.id.motion);
        String[] titles = motions.labels(getString(R.string.play_automatic));
        if (titles.length > 2) {
            choices(motion, titles, motions.selected());
        } else {
            content.findViewById(R.id.motion_label).setVisibility(View.GONE);
            motion.setVisibility(View.GONE);
        }
        Spinner speed = content.findViewById(R.id.speed);
        Spinner rate = content.findViewById(R.id.fps);
        CheckBox saver = content.findViewById(R.id.saver);
        CheckBox pause = content.findViewById(R.id.pause);
        PlaybackOptions current = player.options();
        choices(speed, PlaybackOptions.SPEEDS, current.speed);
        choices(rate, PlaybackOptions.RATES, current.fps);
        saver.setChecked(current.saver);
        pause.setChecked(current.paused);
        new AlertDialog.Builder(this).setTitle(getString(R.string.play_options)).setView(content)
                .setNegativeButton(getString(android.R.string.cancel), null)
                .setPositiveButton(getString(android.R.string.ok), (dialog, which) -> {
                    findViewById(R.id.play_options).setEnabled(false);
                    player.options(new PlaybackOptions(
                            PlaybackOptions.SPEEDS[speed.getSelectedItemPosition()],
                            PlaybackOptions.RATES[rate.getSelectedItemPosition()],
                            saver.isChecked(), pause.isChecked(),
                            motions.key(Math.max(0, motion.getSelectedItemPosition()))), this::displayOptions);
                }).show();
    }

    @Override protected void ready(String label, String error) {
        if (incoming != null) {
            incoming.delete();
            incoming = null;
        }
        super.ready(label, error);
        findViewById(R.id.play_options).setEnabled(findViewById(R.id.apply).isEnabled());
    }
}
