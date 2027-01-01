package vdo.mex.out.gfx;

/**
 * Method contract referenced by the OEM MGraphicPresMgr and its popup tasks.
 */
public interface AnimatedPopupInterface {
    long getDelay();
    void popupShowRepaint();
    void popupHideRepaint();
}
