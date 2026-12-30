package io.github.moeary.fuwamado;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.util.Base64;
import android.webkit.ValueCallback;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;
import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.URLConnection;
import java.util.ArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONException;
import org.json.JSONObject;

/** External files always come from the picker. Wallpaper previews use one private ZIP. */
final class Documents {
    private static final int OPEN = 1, SAVE = 2;
    private static final String PLAYER = "dev.fletanim.wallpaper.PreviewActivity";
    private final Activity activity;
    private final LibraryFiles library;
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private ValueCallback<Uri[]> selection;
    private WebMessagePort channel;
    private boolean picking;
    private String ticket;
    private File candidate;
    private String language;
    // Access the stream and its counter only on the I/O thread.
    private OutputStream stream;
    private long remaining;

    Documents(Activity activity) {
        this.activity = activity;
        library = new LibraryFiles(activity);
    }

    void attach(WebView view) {
        if (channel != null) return;
        WebMessagePort[] ports = view.createWebMessageChannel();
        channel = ports[0];
        channel.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override
            public void onMessage(WebMessagePort source, WebMessage message) {
                if (source == channel) receive(message.getData());
            }
        });
        view.postWebMessage(new WebMessage("fuwamado-documents", new WebMessagePort[]{ports[1]}),
                Uri.parse(OfflineSite.ORIGIN));
    }

    void choose(ValueCallback<Uri[]> result, boolean multiple) {
        if (selection != null || picking) {
            result.onReceiveValue(null);
            return;
        }
        selection = result;
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, multiple);
        try {
            activity.startActivityForResult(intent, OPEN);
        } catch (ActivityNotFoundException e) {
            result(OPEN, null);
        }
    }

    private static boolean content(Uri uri) {
        return uri != null && "content".equals(uri.getScheme());
    }

    private Intent preview() {
        return new Intent().setClassName(activity, PLAYER).putExtra("language", language);
    }

    private void open(String id, File model) {
        try {
            Intent intent = preview();
            if (model != null) intent.putExtra("preview", id);
            activity.startActivity(intent);
            reply(id, model == null ? "opened" : "saved");
        } catch (ActivityNotFoundException | SecurityException error) {
            if (model != null) model.delete();
            reply(id, "error");
        }
    }

    void result(int request, Intent data) {
        Uri uri = data == null ? null : data.getData();
        if (request == OPEN && selection != null) {
            ArrayList<Uri> list = new ArrayList<>();
            ClipData files = data == null ? null : data.getClipData();
            if (files != null) {
                for (int i = 0; i < files.getItemCount(); i++) {
                    Uri file = files.getItemAt(i).getUri();
                    if (content(file)) list.add(file);
                }
            } else if (content(uri)) {
                list.add(uri);
            }
            ValueCallback<Uri[]> callback = selection;
            selection = null;
            callback.onReceiveValue(list.isEmpty() ? null : list.toArray(new Uri[0]));
        } else if (request == SAVE && picking) {
            picking = false;
            if (ticket == null) return;
            if (!content(uri)) {
                stop("cancelled");
                return;
            }
            perform("ready", () -> {
                OutputStream destination = activity.getContentResolver().openOutputStream(uri, "wt");
                if (destination == null) throw new IOException("Cannot open the selected document");
                stream = new BufferedOutputStream(destination);
            });
        }
    }

    private void receive(String text) {
        if (text == null || text.length() > 180000) return;
        try {
            JSONObject message = new JSONObject(text);
            String id = message.getString("id");
            if (!id.matches("[0-9a-f]{32}")) return;
            String action = message.getString("action");
            if (action.startsWith("library.")) {
                io.execute(() -> {
                    String response = library.respond(message, id);
                    activity.runOnUiThread(() -> {
                        if (channel != null) channel.postMessage(new WebMessage(response));
                    });
                });
                return;
            }
            if (action.equals("create") || action.equals("wallpaper") || action.equals("open")) {
                if (ticket != null || picking || selection != null) {
                    reply(id, "busy");
                    return;
                }
                language = message.optString("language");
                if (action.equals("open")) {
                    open(id, null);
                    return;
                }
                String name = message.getString("name");
                long size = message.getLong("size");
                if (size < 0 || name.isEmpty() || name.matches(".*[\\\\/\\p{Cntrl}].*")
                        || ".".equals(name) || "..".equals(name)) {
                    reply(id, "error");
                    return;
                }
                ticket = id;
                io.execute(() -> remaining = size);
                if (action.equals("wallpaper")) {
                    if (size == 0 || size > 96L * 1024 * 1024 || !name.endsWith(".zip")
                            || preview().resolveActivityInfo(activity.getPackageManager(), 0) == null) {
                        stop("error");
                        return;
                    }
                    File model = new File(activity.getCacheDir(), "preview-" + id + ".zip");
                    candidate = model;
                    perform("ready", () -> stream = new BufferedOutputStream(new FileOutputStream(model)));
                    return;
                }
                String mime = URLConnection.guessContentTypeFromName(name);
                Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                        .setType(mime == null ? "application/octet-stream" : mime).putExtra(Intent.EXTRA_TITLE, name);
                picking = true;
                try {
                    activity.startActivityForResult(intent, SAVE);
                    reply(id, "picker");
                } catch (ActivityNotFoundException e) {
                    picking = false;
                    stop("error");
                }
            } else if (id.equals(ticket) && action.equals("abort")) {
                stop("cancelled");
            } else if (id.equals(ticket) && !picking && action.equals("write")) {
                String payload = message.getString("data");
                perform("next", () -> {
                    byte[] block = Base64.decode(payload, Base64.NO_WRAP);
                    if (stream == null || block.length > remaining) throw new IOException("Invalid block");
                    stream.write(block);
                    remaining -= block.length;
                });
            } else if (id.equals(ticket) && !picking && action.equals("finish")) {
                perform("saved", () -> {
                    if (stream == null || remaining != 0) throw new IOException("Incomplete export");
                    stream.close();
                    stream = null;
                });
            }
        } catch (JSONException e) {
            if (ticket != null) stop("error");
        }
    }

    private interface Write {
        void run() throws IOException;
    }

    private void perform(String result, Write work) {
        final String id = ticket;
        io.execute(() -> {
            try {
                work.run();
                activity.runOnUiThread(() -> {
                    if (!id.equals(ticket)) return;
                    if (result.equals("saved")) {
                        ticket = null;
                        if (candidate != null) {
                            File model = candidate;
                            candidate = null;
                            open(id, model);
                            return;
                        }
                    }
                    reply(id, result);
                });
            } catch (IOException | RuntimeException e) {
                activity.runOnUiThread(() -> {
                    if (id.equals(ticket)) stop("error");
                });
            }
        });
    }

    private void stop(String result) {
        String id = ticket;
        ticket = null;
        File model = candidate;
        candidate = null;
        io.execute(() -> {
            if (stream != null) {
                try {
                    stream.close();
                } catch (IOException ignored) {
                }
                stream = null;
            }
            if (model != null) model.delete();
        });
        if (id != null) reply(id, result);
    }

    private void reply(String id, String result) {
        if (channel == null) return;
        channel.postMessage(new WebMessage("{\"id\":\"" + id + "\",\"result\":\"" + result + "\"}"));
    }

    void close() {
        if (selection != null) result(OPEN, null);
        if (channel != null) channel.close();
        channel = null;
        stop("cancelled");
        io.execute(library::close);
        io.shutdown();
    }
}
