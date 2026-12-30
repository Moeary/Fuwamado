package io.github.moeary.fuwamado;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteException;
import android.util.Base64;
import android.util.Log;
import java.io.File;
import java.io.IOException;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Android backing store for the editor's /data filesystem. The desktop library.db
 * keeps its normal format. Names are SQLite keys, never host filesystem paths.
 * All requests run on the same Documents I/O thread, including transaction cleanup.
 */
final class LibraryFiles {
    private static final int BLOCK = 96 * 1024;
    private final Context context;
    private SQLiteDatabase db;
    private String writing;
    private int part;
    private long remaining;

    LibraryFiles(Context context) {
        this.context = context.getApplicationContext();
    }

    private void open() throws IOException {
        if (db != null) return;
        File file = new File(context.getFilesDir(), "editor-files.db");
        // Android's default corruption handler deletes the DB. Preserve it for recovery.
        SQLiteDatabase connection = SQLiteDatabase.openDatabase(file.getPath(), null,
                SQLiteDatabase.CREATE_IF_NECESSARY | SQLiteDatabase.NO_LOCALIZED_COLLATORS,
                damaged -> { throw new SQLiteException("Cannot read the editor store"); });
        try {
            connection.setForeignKeyConstraintsEnabled(true);
            connection.execSQL("CREATE TABLE IF NOT EXISTS entries(name TEXT PRIMARY KEY, size INTEGER NOT NULL,"
                    + " modified INTEGER NOT NULL DEFAULT 0)");
            // PRAGMA user_version tracks concurrent editors, not schema versions.
            try (Cursor columns = connection.rawQuery("SELECT * FROM entries LIMIT 0", null)) {
                if (columns.getColumnIndex("modified") < 0) {
                    connection.execSQL("ALTER TABLE entries ADD COLUMN modified INTEGER NOT NULL DEFAULT 0");
                }
            }
            connection.execSQL("CREATE TABLE IF NOT EXISTS blocks(name TEXT REFERENCES entries(name) ON DELETE CASCADE,"
                    + " part INTEGER, bytes BLOB NOT NULL, PRIMARY KEY(name,part)) WITHOUT ROWID");
            db = connection;
        } finally {
            if (db == null) connection.close();
        }
    }

    private static String name(JSONObject message) throws JSONException, IOException {
        String value = message.getString("name");
        if (value.isEmpty() || value.length() > 4096 || value.indexOf(0) >= 0 || value.contains("\\")) {
            throw new IOException("Invalid library key");
        }
        for (String item : value.split("/", -1)) {
            if (item.isEmpty() || item.equals(".") || item.equals("..")) throw new IOException("Invalid library key");
        }
        return value;
    }

    private void abort() {
        writing = null;
        if (db != null && db.inTransaction()) db.endTransaction();
    }

    private void run(JSONObject request, JSONObject reply) throws JSONException, IOException {
        open();
        String action = request.getString("action");
        if (action.equals("library.abort")) {
            abort();
            return;
        }
        if (action.equals("library.begin")) {
            if (db.inTransaction()) throw new IOException("An earlier write was not closed");
            db.beginTransaction();
        }
        if (action.equals("library.list") || action.equals("library.read") || action.equals("library.begin")) {
            int revision = db.getVersion();
            if (request.has("revision") && request.getInt("revision") != revision) {
                throw new IOException("Another editor saved this library");
            }
            if (action.equals("library.begin")) {
                if (!request.has("revision")) throw new IOException("Missing library revision");
                return;
            }
            if (db.inTransaction()) throw new IOException("Read while writing");
            if (action.equals("library.list")) {
                reply.put("revision", revision);
                int after = request.getInt("after");
                JSONArray files = new JSONArray();
                try (Cursor cursor = db.rawQuery("SELECT rowid,name,size,modified FROM entries"
                        + " WHERE rowid>? ORDER BY rowid LIMIT 32",
                        new String[]{Integer.toString(after)})) {
                    int characters = 0;
                    while (cursor.moveToNext()) {
                        after = cursor.getInt(0);
                        String key = cursor.getString(1);
                        files.put(new JSONArray().put(key).put(cursor.getLong(2)).put(cursor.getLong(3)));
                        characters += key.length();
                        if (characters >= 18000) break;
                    }
                }
                reply.put("files", files);
                reply.put("after", after);
            } else {
                try (Cursor cursor = db.rawQuery("SELECT bytes FROM blocks WHERE name=? AND part=?",
                        new String[]{name(request), Integer.toString(request.getInt("part"))})) {
                    if (!cursor.moveToFirst()) throw new IOException("Missing file block");
                    reply.put("data", Base64.encodeToString(cursor.getBlob(0), Base64.NO_WRAP));
                }
            }
            return;
        }

        if (!db.inTransaction()) throw new IOException("No library transaction");
        if (action.equals("library.write")) {
            byte[] data = Base64.decode(request.getString("data"), Base64.NO_WRAP);
            if (writing == null || data.length != Math.min(BLOCK, remaining)) throw new IOException("Invalid file block");
            db.execSQL("INSERT INTO blocks VALUES(?,?,?)", new Object[]{writing, part++, data});
            remaining -= data.length;
            if (remaining == 0) writing = null;
            return;
        }
        if (writing != null) throw new IOException("Incomplete file");
        if (action.equals("library.remove") || action.equals("library.put")) {
            String key = name(request);
            db.delete("entries", "name=?", new String[]{key});
            if (action.equals("library.put")) {
                long size = request.getLong("size");
                if (size < -1) throw new IOException("Invalid entry size");
                db.execSQL("INSERT INTO entries(name,size,modified) VALUES(?,?,?)",
                        new Object[]{key, size, request.getLong("modified")});
                if (size > 0) {
                    writing = key;
                    part = 0;
                    remaining = size;
                }
            }
        } else if (action.equals("library.commit")) {
            int next = Math.addExact(db.getVersion(), 1);
            db.setVersion(next);
            db.setTransactionSuccessful();
            db.endTransaction();
            reply.put("revision", next);
        } else {
            throw new IOException("Unknown library request");
        }
    }

    String respond(JSONObject request, String id) {
        JSONObject reply = new JSONObject();
        try {
            run(request, reply);
            return reply.put("id", id).put("result", "ok").toString();
        } catch (IOException | RuntimeException | JSONException error) {
            Log.w("Fuwamado", "Could not sync local library", error);
            close();
            return "{\"id\":\"" + id + "\",\"result\":\"error\"}";
        }
    }

    void close() {
        if (db == null) return;
        try {
            abort();
        } finally {
            db.close();
            db = null;
        }
    }
}
