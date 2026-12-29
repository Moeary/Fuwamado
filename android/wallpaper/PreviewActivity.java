package dev.fletanim.wallpaper;

import android.content.Context;
import android.content.res.Configuration;
import android.content.res.Resources;
import android.net.Uri;
import android.os.Bundle;
import android.view.ContextThemeWrapper;
import java.io.File;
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
        String id = getIntent().getStringExtra("preview");
        if (id != null && id.matches("[0-9a-f]{32}")) {
            File model = new File(getCacheDir(), "preview-" + id + ".zip");
            if (model.isFile()) {
                incoming = model;
                select(Uri.fromFile(model));
            }
        }
    }

    @Override protected void ready(String label, String error) {
        if (incoming != null) {
            incoming.delete();
            incoming = null;
        }
        super.ready(label, error);
    }
}
