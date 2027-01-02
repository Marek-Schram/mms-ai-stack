package hq.board;

import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.Set;

/** Which open decisions he has not been told about. Plain Java, so tests/test_android.py can run it. */
final class Waiting {
    private Waiting() {}

    /** Open now and not told before. */
    static Set<String> fresh(Set<String> told, Collection<String> open) {
        Set<String> out = new LinkedHashSet<>(open);
        out.removeAll(told);
        return out;
    }

    /** What to remember. When the Mac mini was not sure, a missing decision may still be open: do not tell him twice. */
    static Set<String> remember(Set<String> told, Collection<String> open, boolean sure) {
        Set<String> out = new LinkedHashSet<>(open);
        if (!sure) out.addAll(told);
        return out;
    }
}
