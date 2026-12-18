package com.androidmulti.browser;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.webkit.CookieManager;
import android.webkit.GeolocationPermissions;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/**
 * Minimal browser built on the system WebView (Chromium engine), shipped with AndroidMulti so every
 * instance has a browser without Google services. Scripts find the views by content description:
 * "地址栏" (address bar), "前往", "后退", "刷新", and "页面状态" whose text is 加载中 / 完成 / 出错：...
 */
public class MainActivity extends Activity {
    private WebView web;
    private EditText address;
    private ProgressBar progress;
    private TextView state;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        Context c = this;
        int pad = dp(4);

        LinearLayout root = new LinearLayout(c);
        root.setOrientation(LinearLayout.VERTICAL);

        LinearLayout bar = new LinearLayout(c);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(pad, pad, pad, pad);

        Button back = button("‹", "后退");
        back.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { if (web.canGoBack()) web.goBack(); }
        });
        address = new EditText(c);
        address.setSingleLine(true);
        address.setHint("输入网址");
        address.setContentDescription("地址栏");
        address.setImeOptions(EditorInfo.IME_ACTION_GO);
        address.setSelectAllOnFocus(true);
        address.setOnEditorActionListener(new TextView.OnEditorActionListener() {
            public boolean onEditorAction(TextView v, int id, KeyEvent e) {
                go(address.getText().toString());
                return true;
            }
        });
        Button goBtn = button("前往", "前往");
        goBtn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { go(address.getText().toString()); }
        });
        Button reload = button("↻", "刷新");
        reload.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { web.reload(); }
        });
        bar.addView(back, new LinearLayout.LayoutParams(dp(44), ViewGroup.LayoutParams.WRAP_CONTENT));
        bar.addView(address, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        bar.addView(goBtn, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        bar.addView(reload, new LinearLayout.LayoutParams(dp(44), ViewGroup.LayoutParams.WRAP_CONTENT));

        progress = new ProgressBar(c, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        state = new TextView(c);
        state.setContentDescription("页面状态");
        state.setTextSize(10);
        state.setPadding(pad * 2, 0, pad * 2, 0);
        state.setText("空白");

        web = new WebView(c);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setBuiltInZoomControls(true);
        s.setDisplayZoomControls(false);
        s.setSupportMultipleWindows(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, String url) {
                return !(url.startsWith("http:") || url.startsWith("https:") || url.startsWith("about:"));
            }
            @Override
            public void onPageStarted(WebView v, String url, Bitmap icon) {
                address.setText(url);
                state.setText("加载中");
                progress.setVisibility(View.VISIBLE);
            }
            @Override
            public void onPageFinished(WebView v, String url) {
                address.setText(url);
                CharSequence st = state.getText();
                if (st == null || !st.toString().startsWith("出错")) state.setText("完成");
                progress.setVisibility(View.GONE);
                setTitle(v.getTitle());
            }
            @Override
            public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) state.setText("出错：" + err.getDescription());
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView v, int p) { progress.setProgress(p); }
            @Override
            public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback cb) {
                cb.invoke(origin, false, false);   // never share location
            }
            @Override
            public void onPermissionRequest(PermissionRequest r) { r.deny(); }   // no camera or microphone
        });

        root.addView(bar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(progress, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));
        root.addView(state, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(web, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);

        if (saved != null) web.restoreState(saved);
        if (!openFromIntent(getIntent()) && saved == null) web.loadUrl("about:blank");
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        openFromIntent(i);
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack(); else super.onBackPressed();
    }

    private boolean openFromIntent(Intent i) {
        if (i == null) return false;
        Uri u = i.getData();
        String url = u != null ? u.toString() : i.getStringExtra("url");
        if (url == null || url.isEmpty()) return false;
        go(url);
        return true;
    }

    private void go(String text) {
        String url = text == null ? "" : text.trim();
        if (url.isEmpty()) return;
        if (!url.matches("(?i)^(https?|about):.*")) {
            if (!url.contains(".") || url.contains(" ")) {
                state.setText("出错：请输入完整网址，例如 example.com");
                return;
            }
            url = "https://" + url;
        }
        address.setText(url);
        InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
        if (imm != null) imm.hideSoftInputFromWindow(address.getWindowToken(), 0);
        web.requestFocus();
        web.loadUrl(url);
    }

    private Button button(String text, String desc) {
        Button b = new Button(this);
        b.setText(text);
        b.setContentDescription(desc);
        b.setAllCaps(false);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        return b;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
