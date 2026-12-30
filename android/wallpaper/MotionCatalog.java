package dev.fletanim.wallpaper;

import java.io.IOException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Set;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Offer only motions in this archive. The native runtime still validates and draws the selected motion. */
final class MotionCatalog {
    private final String requested;
    private final List<String> labels = new ArrayList<>(), keys = new ArrayList<>();
    private final Set<String> seen = new HashSet<>();
    private int selected;

    MotionCatalog(String requested) {
        this.requested = requested;
        keys.add("");
        labels.add("");
    }

    int selected() { return selected; }
    String key(int index) { return keys.get(index); }

    String[] labels(String automatic) {
        String[] items = labels.toArray(new String[0]);
        items[0] = automatic;
        return items;
    }

    private boolean add(ZipEntry model, String id, String caption) {
        // Scope a choice to its source document. There is no file lookup by stored key.
        if (model == null || id.isEmpty() || id.length() > 512 || keys.size() > 1024) return false;
        String key = model.getCrc() + ":" + id;
        if (!seen.add(key)) return false;
        keys.add(key);
        labels.add(caption.length() <= 120 ? caption : "…" + caption.substring(caption.length() - 119));
        if (!requested.equals(key)) return false;
        selected = keys.size() - 1;
        return true;
    }

    JSONObject live(ZipFile archive, String name, String root, JSONObject groups) throws JSONException {
        if (groups == null) return null;
        JSONObject picked = null;
        ZipEntry model = archive.getEntry(name);
        for (Iterator<String> names = groups.keys(); names.hasNext();) {
            String group = names.next();
            JSONArray entries = groups.optJSONArray(group);
            for (int i = 0; entries != null && i < entries.length(); i++) {
                JSONObject item = entries.optJSONObject(i);
                if (item == null || item.optString("File").isEmpty()) continue;
                try {
                    String path = ModelArchive.safeName(root + item.optString("File"));
                    ZipEntry motion = archive.getEntry(path);
                    if (motion == null || motion.isDirectory()) continue;
                    String label = path.substring(path.lastIndexOf('/') + 1).replace(".motion3.json", "");
                    if (add(model, path, group.isEmpty() ? label : group + " · " + label)) picked = item;
                } catch (IOException invalid) {
                    // Do not offer an unsafe path, even if the model's ordinary idle is valid.
                }
            }
        }
        if (picked == null) return groups;
        return new JSONObject().put("Idle", new JSONArray().put(picked));
    }

    void spine(ZipEntry model, JSONObject document) throws JSONException {
        JSONObject animations = document.optJSONObject("animations");
        if (animations == null) return;
        String picked = null;
        for (Iterator<String> names = animations.keys(); names.hasNext();) {
            String name = names.next();
            if (animations.optJSONObject(name) != null && add(model, name, name)) picked = name;
        }
        // This document belongs to the current load. Never rewrite the original ZIP.
        if (picked != null) document.put("animations", new JSONObject().put(picked, animations.get(picked)));
    }
}
