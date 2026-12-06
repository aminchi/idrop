package com.idrop.companion;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;

/**
 * The list of every nearby device: tick one or more and press "Send to N selected", or press one device's
 * own Send button. Shared by the home screen and the Share screen.
 */
final class DeviceList {
    private DeviceList() { }

    interface Send { void to(List<Beacon.Peer> peers); }

    static void render(Activity a, Ui ui, LinearLayout box, List<Beacon.Peer> list, Set<String> selected, Send send) {
        box.removeAllViews();
        List<String> ids = new ArrayList<>();
        for (Beacon.Peer p : list) ids.add(p.id);
        selected.retainAll(ids);                       // forget devices that left
        for (Beacon.Peer p : list) {
            LinearLayout row = new LinearLayout(a);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setPadding(ui.dp(6), ui.dp(2), ui.dp(6), ui.dp(2));
            GradientDrawable bg = new GradientDrawable();
            bg.setCornerRadius(ui.dp(12));
            bg.setColor(ui.bg);
            if (selected.contains(p.id)) bg.setStroke(ui.dp(2), ui.acc);
            row.setBackground(bg);

            CheckBox ck = new CheckBox(a);
            ck.setChecked(selected.contains(p.id));
            ck.setButtonTintList(ColorStateList.valueOf(ui.acc));
            ck.setContentDescription("Select " + p.name);
            row.addView(ck);
            TextView name = ui.text((p.isPhone() ? "📱  " : "💻  ") + p.name, 16, ui.fg, true);
            name.setPadding(ui.dp(2), ui.dp(12), ui.dp(4), ui.dp(12));
            row.addView(name, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
            Button one = ui.button("Send", false);
            one.setTextSize(14);
            one.setMinHeight(ui.dp(38));
            one.setMinimumHeight(ui.dp(38));
            one.setContentDescription("Send to " + p.name + " only");
            one.setOnClickListener(v -> {
                List<Beacon.Peer> just = new ArrayList<>();
                just.add(p);
                send.to(just);
            });
            row.addView(one);

            Runnable toggle = () -> {
                if (!selected.remove(p.id)) selected.add(p.id);
                render(a, ui, box, list, selected, send);
            };
            ck.setOnClickListener(v -> toggle.run());
            name.setOnClickListener(v -> toggle.run());
            box.addView(row, ui.matchWrap(6));
        }
        if (!selected.isEmpty()) {
            List<Beacon.Peer> chosen = new ArrayList<>();
            for (Beacon.Peer p : list) if (selected.contains(p.id)) chosen.add(p);
            Button many = ui.button(chosen.size() == 1 ? "Send to " + chosen.get(0).name
                    : "Send to " + chosen.size() + " selected devices", true);
            many.setOnClickListener(v -> send.to(chosen));
            box.addView(many, ui.matchWrap(10));
        }
    }
}
