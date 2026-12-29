package io.github.moeary.fuwamado;

import android.content.res.AssetManager;
import android.net.Uri;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URLConnection;
import java.util.Collections;

/** Serve the bundled site at a stable secure origin. There is no network fallback. */
final class OfflineSite extends WebViewClient {
    static final String ORIGIN = "https://appassets.androidplatform.net";
    private final AssetManager assets;
    private final Documents documents;

    OfflineSite(AssetManager assets, Documents documents) {
        this.assets = assets;
        this.documents = documents;
    }

    private static boolean local(Uri uri) {
        return "https".equals(uri.getScheme()) && "appassets.androidplatform.net".equals(uri.getEncodedAuthority());
    }

    @Override
    public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        // Hash changes are handled by Flutter. Never navigate to an external page
        // or replace the current edit session with a file chooser page.
        return !local(request.getUrl()) || !"/".equals(request.getUrl().getPath());
    }

    @Override
    public void onPageFinished(WebView view, String url) {
        Uri uri = Uri.parse(url);
        if (local(uri) && "/".equals(uri.getPath())) documents.attach(view);
    }

    @Override
    public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
        Uri uri = request.getUrl();
        String path = uri.getPath();
        if (local(uri) && "GET".equals(request.getMethod()) && path != null && path.startsWith("/")
                && !path.contains("..") && !path.contains("\\") && !path.contains("//") && path.indexOf(0) < 0) {
            String name = "/".equals(path) ? "index.html" : path.substring(1);
            try {
                InputStream input = assets.open("site/" + name, AssetManager.ACCESS_STREAMING);
                String mime = type(name);
                String encoding = mime.startsWith("text/") ? "UTF-8" : null;
                return new WebResourceResponse(mime, encoding, 200, "OK",
                        Collections.singletonMap("Cache-Control", "no-store"), input);
            } catch (IOException ignored) {
                // Missing assets and non-local URLs get the same response.
            }
        }
        return new WebResourceResponse("text/plain", "UTF-8", 404, "Not Found",
                Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
    }

    private static String type(String path) {
        if (path.endsWith(".js") || path.endsWith(".mjs")) return "text/javascript";
        if (path.endsWith(".html")) return "text/html";
        if (path.endsWith(".json")) return "application/json";
        if (path.endsWith(".wasm")) return "application/wasm";
        if (path.endsWith(".woff2")) return "font/woff2";
        if (path.endsWith(".ttf")) return "font/ttf";
        String guess = URLConnection.guessContentTypeFromName(path);
        return guess == null ? "application/octet-stream" : guess;
    }
}
