package com.idrop.companion;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Colours and small view builders shared by both screens (matches the iDrop web page). */
final class Ui {
    final Activity a;
    final boolean night;
    final int bg, card, fg, mut, acc, ok, bad;

    Ui(Activity a) {
        this.a = a;
        night = Conn.isNight(a);
        bg = night ? 0xFF000000 : 0xFFF2F2F7;
        card = night ? 0xFF1C1C1E : 0xFFFFFFFF;
        fg = night ? 0xFFF2F2F7 : 0xFF111111;
        mut = night ? 0xFF98989F : 0xFF6B6B70;
        acc = 0xFF0A84FF;
        ok = night ? 0xFF30D158 : 0xFF248A3D;
        bad = night ? 0xFFFF453A : 0xFFD70015;
    }

    int dp(float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, a.getResources().getDisplayMetrics()));
    }

    TextView text(String s, float sp, int color, boolean bold) {
        TextView t = new TextView(a);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }

    Button button(String s, boolean primary) {
        Button b = new Button(a);
        b.setText(s);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, primary ? 17 : 15);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setTextColor(primary ? Color.WHITE : acc);
        GradientDrawable d = new GradientDrawable();
        d.setCornerRadius(dp(12));
        d.setColor(primary ? acc : card);
        b.setBackground(d);
        b.setBackgroundTintList((ColorStateList) null);
        b.setStateListAnimator(null);
        b.setMinHeight(dp(primary ? 52 : 46));
        b.setPadding(dp(16), 0, dp(16), 0);
        return b;
    }

    LinearLayout cardBox() {
        LinearLayout l = new LinearLayout(a);
        l.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable d = new GradientDrawable();
        d.setCornerRadius(dp(14));
        d.setColor(card);
        l.setBackground(d);
        l.setPadding(dp(16), dp(14), dp(16), dp(14));
        return l;
    }

    LinearLayout.LayoutParams matchWrap(int topMarginDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        p.topMargin = dp(topMarginDp);
        return p;
    }

    /** Android 15+ draws apps edge to edge: keep content clear of the status bar, nav bar and keyboard. */
    void fitSystemBars(View root) {
        a.getWindow().setStatusBarColor(Color.TRANSPARENT);
        a.getWindow().setNavigationBarColor(Color.TRANSPARENT);
        int flags = root.getSystemUiVisibility();
        if (!night) flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
        root.setSystemUiVisibility(flags | View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        root.setOnApplyWindowInsetsListener((v, ins) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets b = ins.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime()
                        | WindowInsets.Type.displayCutout());
                v.setPadding(b.left, b.top, b.right, b.bottom);
            } else {
                v.setPadding(ins.getSystemWindowInsetLeft(), ins.getSystemWindowInsetTop(),
                        ins.getSystemWindowInsetRight(), ins.getSystemWindowInsetBottom());
            }
            return WindowInsets.CONSUMED;
        });
    }

    static int center() { return Gravity.CENTER; }
}
