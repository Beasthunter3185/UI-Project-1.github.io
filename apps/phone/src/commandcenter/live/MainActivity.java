package commandcenter.live;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.ArrayList;

/** The one screen: the orb, both texts, and the buttons. A talk starts only with a tap here. */
public final class MainActivity extends Activity {
    private static final int INK = 0xfff5ebdc, MUTED = 0xffb8a993, BACK = 0xff0c0a09;
    private final Handler clock = new Handler(Looper.getMainLooper());
    private TextView state, you, answer, note;
    private Button dashboard, pause, end;
    private OrbView orb;
    private boolean visible;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setBackgroundColor(BACK);
        page.setOnApplyWindowInsetsListener((view, insets) -> {
            int side = px(16), top = insets.getSystemWindowInsetTop(), bottom = insets.getSystemWindowInsetBottom();
            view.setPadding(side, side + top, side, side + bottom);
            return insets;
        });
        state = text(18, INK);
        state.setGravity(Gravity.CENTER);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        page.addView(state, across());
        orb = new OrbView(this);
        orb.setOnClickListener((view) -> tapped());
        page.addView(orb, new LinearLayout.LayoutParams(-1, 0, 1));
        LinearLayout words = new LinearLayout(this);
        words.setOrientation(LinearLayout.VERTICAL);
        words.addView(you = text(15, MUTED));
        words.addView(answer = text(17, INK));
        words.addView(note = text(15, MUTED));
        answer.setTextIsSelectable(true);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(words);
        page.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        page.addView(dashboard = button("Open the dashboard", (view) -> browse()), across());
        LinearLayout row = new LinearLayout(this);
        row.addView(pause = button("Pause", (view) -> send(LiveService.now != null && "paused".equals(LiveService.now.talk.state) ? LiveService.TAP : LiveService.PAUSE)), new LinearLayout.LayoutParams(0, -2, 1));
        row.addView(end = button("End", (view) -> send(LiveService.END)), new LinearLayout.LayoutParams(0, -2, 1));
        row.addView(button("Settings", (view) -> settings()), new LinearLayout.LayoutParams(0, -2, 1));
        page.addView(row, across());
        setContentView(page);
        if (Settings.address(this).isEmpty()) settings();
    }

    private int px(int dp) { return Math.round(dp * getResources().getDisplayMetrics().density); }
    private static LinearLayout.LayoutParams across() { return new LinearLayout.LayoutParams(-1, -2); }

    private TextView text(int size, int colour) {
        TextView made = new TextView(this);
        made.setTextSize(size);
        made.setTextColor(colour);
        made.setPadding(0, px(4), 0, px(4));
        return made;
    }

    private Button button(String label, View.OnClickListener does) {
        Button made = new Button(this);
        made.setText(label);
        made.setAllCaps(false);
        made.setMinHeight(px(48));
        made.setOnClickListener(does);
        return made;
    }

    @Override protected void onStart() { super.onStart(); visible = true; draw(); }
    @Override protected void onStop() { visible = false; clock.removeCallbacksAndMessages(null); super.onStop(); }

    private void draw() {
        if (!visible) return;
        LiveService live = LiveService.now;
        put(state, live != null ? live.line() : LiveService.lastWhy.isEmpty() || Look.why(LiveService.lastWhy).isEmpty() ? Look.line("off", "", true) : "Ended: " + Look.why(LiveService.lastWhy));
        put(you, live == null ? "" : live.talk.you);
        put(answer, live == null ? "" : live.talk.answer);
        put(note, live == null ? LiveService.lastNote : live.talk.card ? "This needs your hand. Press it in the dashboard, in the Ask tab." : live.talk.note);
        pause.setVisibility(live == null ? View.GONE : View.VISIBLE);
        end.setVisibility(live == null ? View.GONE : View.VISIBLE);
        put(pause, live != null && "paused".equals(live.talk.state) ? "Go on" : "Pause");
        if (live != null) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        orb.invalidate();
        clock.removeCallbacksAndMessages(null);
        clock.postDelayed(this::draw, 200);
    }

    private static void put(TextView into, String text) { if (!into.getText().toString().equals(text)) into.setText(text); }

    private void send(String what) { if (LiveService.now != null) startService(new Intent(this, LiveService.class).setAction(what)); }

    private void tapped() {
        if (LiveService.now != null) { send(LiveService.TAP); return; }
        if (Settings.address(this).isEmpty()) { settings(); return; }
        ArrayList<String> ask = new ArrayList<>();
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) ask.add(Manifest.permission.RECORD_AUDIO);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED && !Settings.of(this).getBoolean("asked", false)) ask.add(Manifest.permission.POST_NOTIFICATIONS);
        if (ask.isEmpty()) begin();
        else requestPermissions(ask.toArray(new String[0]), 1);
    }

    @Override public void onRequestPermissionsResult(int code, String[] names, int[] results) {
        Settings.of(this).edit().putBoolean("asked", true).apply();  // Without the notification a talk still works.
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) begin();
        else { LiveService.lastWhy = "unreachable"; LiveService.lastNote = "The microphone is not allowed. Allow it in Android's settings for this app."; }
    }

    private void begin() {
        LiveService.lastWhy = LiveService.lastNote = "";
        startForegroundService(new Intent(this, LiveService.class).setAction(Intent.ACTION_MAIN));
    }

    private void browse() {
        if (Settings.address(this).isEmpty()) { settings(); return; }
        try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(Settings.address(this) + "/#ask"))); }
        catch (ActivityNotFoundException exc) { LiveService.lastNote = "No browser was found."; }
    }

    private void settings() {
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(px(24), px(8), px(24), 0);
        TextView label = new TextView(this);
        label.setText("The dashboard's address, as in the browser");
        EditText address = new EditText(this);
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setHint("https://...ts.net");
        address.setText(Settings.address(this));
        address.setId(View.generateViewId());
        label.setLabelFor(address.getId());
        CheckBox locked = new CheckBox(this), interrupt = new CheckBox(this);
        locked.setText("Go on when the screen is locked");
        locked.setChecked(Settings.locked(this));
        interrupt.setText("I may interrupt him by talking (off, if he interrupts himself)");
        interrupt.setChecked(Settings.interrupt(this));
        for (View one : new View[] {label, address, locked, interrupt}) form.addView(one);
        AlertDialog window = new AlertDialog.Builder(this).setTitle("Settings").setView(form).setPositiveButton("Save", null).setNegativeButton("Cancel", null).show();
        window.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener((view) -> {
            String clean = Address.clean(address.getText().toString());
            if (clean.isEmpty()) { address.setError("An address like https://name.tailnet.ts.net"); return; }
            Settings.of(this).edit().putString("address", clean).putBoolean("locked", locked.isChecked()).putBoolean("interrupt", interrupt.isChecked()).apply();
            if (LiveService.now != null) LiveService.now.talk.interrupting(interrupt.isChecked());
            window.dismiss();
        });
    }
}
