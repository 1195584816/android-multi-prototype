package msync;

import android.os.SystemClock;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.MotionEvent;

import java.lang.reflect.Method;

/** 在安卓上把事件注入系统（和 scrcpy 一样通过 InputManager 的隐藏接口）。 */
final class AndroidSink implements Core.Sink, Core.Clock {

    private static final int INJECT_ASYNC = 0;
    private final Object manager;
    private final Method inject;
    private final MotionEvent.PointerProperties[] props = {new MotionEvent.PointerProperties()};
    private final MotionEvent.PointerCoords[] coords = {new MotionEvent.PointerCoords()};

    AndroidSink() throws Exception {
        Object m;
        Class<?> cls;
        try {
            // 安卓 14 起放在 InputManagerGlobal
            cls = Class.forName("android.hardware.input.InputManagerGlobal");
        } catch (ClassNotFoundException e) {
            cls = Class.forName("android.hardware.input.InputManager");
        }
        m = cls.getDeclaredMethod("getInstance").invoke(null);
        manager = m;
        inject = cls.getMethod("injectInputEvent", InputEvent.class, int.class);
        props[0].id = 0;
        props[0].toolType = MotionEvent.TOOL_TYPE_FINGER;
        coords[0].size = 1f;
    }

    private void send(InputEvent e) throws Exception {
        Object ok = inject.invoke(manager, e, INJECT_ASYNC);
        if (Boolean.FALSE.equals(ok)) {
            System.err.println("msync: inject failed " + e);
        }
    }

    @Override
    public void touch(int action, int x, int y, float pressure, long downTime, long eventTime) throws Exception {
        coords[0].x = x;
        coords[0].y = y;
        coords[0].pressure = action == Core.ACTION_UP ? 0f : (pressure > 0 ? pressure : 1f);
        MotionEvent e = MotionEvent.obtain(downTime, eventTime, action, 1, props, coords, 0, 0, 1f, 1f,
                0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0);
        try {
            send(e);
        } finally {
            e.recycle();
        }
    }

    @Override
    public void key(int action, int keycode, int repeat, int meta, long downTime, long eventTime) throws Exception {
        send(new KeyEvent(downTime, eventTime, action, keycode, repeat, meta, KeyCharacterMap.VIRTUAL_KEYBOARD, 0,
                0, InputDevice.SOURCE_KEYBOARD));
    }

    @Override
    public void scroll(int x, int y, float h, float v, long eventTime) throws Exception {
        MotionEvent.PointerProperties[] p = {new MotionEvent.PointerProperties()};
        p[0].id = 0;
        p[0].toolType = MotionEvent.TOOL_TYPE_MOUSE;
        MotionEvent.PointerCoords[] c = {new MotionEvent.PointerCoords()};
        c[0].x = x;
        c[0].y = y;
        c[0].setAxisValue(MotionEvent.AXIS_HSCROLL, h);
        c[0].setAxisValue(MotionEvent.AXIS_VSCROLL, v);
        MotionEvent e = MotionEvent.obtain(eventTime, eventTime, MotionEvent.ACTION_SCROLL, 1, p, c, 0, 0, 1f, 1f,
                0, 0, InputDevice.SOURCE_MOUSE, 0);
        try {
            send(e);
        } finally {
            e.recycle();
        }
    }

    @Override
    public long nowMs() {
        return SystemClock.uptimeMillis();
    }

    @Override
    public void sleepMs(long ms) throws InterruptedException {
        Thread.sleep(ms);
    }
}
