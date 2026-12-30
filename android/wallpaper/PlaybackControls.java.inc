    private volatile PlaybackOptions options;
    private volatile MotionCatalog motions = new MotionCatalog("");
    private boolean tryingMotion;

    PlaybackOptions options() { return options; }
    MotionCatalog motions() { return motions; }

    // All model reloads and setting changes run on the same thread as the renderer.
    void options(PlaybackOptions value, java.util.function.Consumer<Boolean> done) {
        GL.post(() -> {
            PlaybackOptions before = options;
            boolean change = !motions.key(motions.selected()).equals(value.motion);
            try {
                if (change) {
                    if (destroyed || active != this || egl == null) throw new IOException("Preview closed");
                    release();
                    options = value;
                    tryingMotion = true;
                    try {
                        start();
                    } finally {
                        tryingMotion = false;
                    }
                    if (egl == null || !motions.key(motions.selected()).equals(value.motion))
                        throw new IOException("Motion unavailable");
                }
                value.save(app);
                options = value;
                if (!change) refreshFrame();
                MAIN.post(() -> done.accept(true));
            } catch (IOException error) {
                if (options != before) {
                    release();
                    options = before;
                    if (!destroyed && active == this) start();
                }
                MAIN.post(() -> done.accept(false));
            }
        });
    }

    private void refreshFrame() {
        if (destroyed || active != this || egl == null) return;
        GL.removeCallbacks(draw);
        previous = 0;
        GL.post(draw);
    }
