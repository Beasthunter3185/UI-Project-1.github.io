package commandcenter.live;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.provider.Settings.Global;
import android.view.View;

/** The orb. Its size follows the loudness of the real sound. */
final class OrbView extends View {
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final boolean calm;
    private double shown;
    private long last = System.nanoTime();

    OrbView(Context context) {
        super(context);
        calm = Global.getFloat(context.getContentResolver(), Global.ANIMATOR_DURATION_SCALE, 1) == 0;  // "Remove animations" is on.
        setContentDescription("Start, interrupt, or go on after a pause");
    }

    @Override protected void onDraw(Canvas canvas) {
        LiveService live = LiveService.now;
        String state = live == null ? "off" : live.talk.state;
        long at = System.nanoTime();
        shown = Look.follow(shown, live == null ? 0 : live.level(), Math.min(0.1, (at - last) / 1e9));
        last = at;
        Look o = Look.of(state, shown, at / 1e9 % 4000, calm);
        float x = getWidth() / 2f, y = getHeight() / 2f, mid = Math.min(x, y), r = (float) (mid * o.size);
        int plain = o.colour & 0xffffff;
        paint.setStyle(Paint.Style.FILL);
        paint.setShader(new RadialGradient(x, y, Math.min(mid, r * 1.5f), new int[] {o.colour, o.colour, plain | 0x66000000, plain}, new float[] {0, 0.13f, 0.67f, 1}, Shader.TileMode.CLAMP));
        paint.setAlpha((int) (255 * o.light));
        canvas.drawCircle(x, y, mid, paint);
        paint.setShader(null);
        paint.setColor(o.colour);
        paint.setAlpha((int) (255 * Math.min(1, o.light + 0.2)));
        canvas.drawCircle(x, y, r * 0.62f, paint);
        if (o.ring != Look.NONE) {
            float edge = mid * 0.88f;
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(4 * getResources().getDisplayMetrics().density);
            paint.setStrokeCap(Paint.Cap.ROUND);
            paint.setAlpha(255);
            boolean whole = o.ring == Look.WHOLE;
            canvas.drawArc(x - edge, y - edge, x + edge, y + edge, whole ? 0 : (float) o.ring * 360, whole ? 360 : 108, false, paint);
        }
        if (live != null) postInvalidateOnAnimation();  // Without a talk it stands still and costs nothing.
    }
}
