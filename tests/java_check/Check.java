package check;
import com.genymobile.scrcpy.control.*;
import java.io.*;
import java.nio.file.*;
public class Check {
    public static void main(String[] a) throws Exception {
        byte[] data = Files.readAllBytes(Paths.get(a[0]));
        ControlMessageReader r = new ControlMessageReader(new ByteArrayInputStream(data));
        ByteArrayInputStream left;
        int n = 0;
        while (true) {
            ControlMessage m;
            try { m = r.read(); } catch (EOFException e) { break; }
            n++;
            StringBuilder sb = new StringBuilder("type=" + m.getType());
            switch (m.getType()) {
                case ControlMessage.TYPE_INJECT_TOUCH_EVENT:
                    sb.append(" action=").append(m.getAction()).append(" pointerId=").append(m.getPointerId())
                      .append(" point=").append(m.getPosition().getPoint().getX()).append(",").append(m.getPosition().getPoint().getY())
                      .append(" screen=").append(m.getPosition().getScreenSize())
                      .append(" pressure=").append(m.getPressure()).append(" actionButton=").append(m.getActionButton())
                      .append(" buttons=").append(m.getButtons()); break;
                case ControlMessage.TYPE_INJECT_KEYCODE:
                    sb.append(" action=").append(m.getAction()).append(" keycode=").append(m.getKeycode())
                      .append(" repeat=").append(m.getRepeat()).append(" meta=").append(m.getMetaState()); break;
                case ControlMessage.TYPE_INJECT_SCROLL_EVENT:
                    sb.append(" point=").append(m.getPosition().getPoint().getX()).append(",").append(m.getPosition().getPoint().getY())
                      .append(" screen=").append(m.getPosition().getScreenSize())
                      .append(" h=").append(m.getHScroll()).append(" v=").append(m.getVScroll()).append(" buttons=").append(m.getButtons()); break;
            }
            System.out.println(sb);
        }
        System.out.println("messages=" + n);
    }
}
