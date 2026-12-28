package commandcenter.live;

import android.content.Context;
import android.content.SharedPreferences;

/** Everything the app keeps on the phone: an address and two switches. No sound, no text, no key. */
final class Settings {
    private Settings() { }

    static SharedPreferences of(Context context) { return context.getSharedPreferences("settings", Context.MODE_PRIVATE); }
    static String address(Context context) { return of(context).getString("address", ""); }
    static boolean locked(Context context) { return of(context).getBoolean("locked", true); }
    static boolean interrupt(Context context) { return of(context).getBoolean("interrupt", true); }
}
