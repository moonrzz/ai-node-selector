"""Native Windows notification-area icon and menu."""

import queue
import threading

import win32api
import win32con
import win32gui


WINDOW_CLASS = "AIResidentialNodeSelectorTray"
CALLBACK = win32con.WM_APP + 1
SHOW = win32con.WM_APP + 2
OPEN_MENU, EXIT_MENU = 100, 101


def show_existing():
    hwnd = win32gui.FindWindow(WINDOW_CLASS, None)
    if hwnd:
        win32gui.PostMessage(hwnd, SHOW, 0, 0)
    return bool(hwnd)


class Tray:
    def __init__(self, icon, title):
        self.icon = icon
        self.title = title
        self.commands = queue.SimpleQueue()
        self.ready = threading.Event()
        self.error = None
        self.hwnd = None
        self.hicon = None
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        if not self.ready.wait(5):
            raise RuntimeError("通知区域初始化超时")
        if self.error:
            raise self.error

    def run(self):
        instance = win32api.GetModuleHandle(None)
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = instance
        window_class.lpszClassName = WINDOW_CLASS
        window_class.lpfnWndProc = self.window_proc
        try:
            self.taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
            win32gui.RegisterClass(window_class)
            self.hwnd = win32gui.CreateWindowEx(
                0, WINDOW_CLASS, self.title, win32con.WS_OVERLAPPED,
                0, 0, 0, 0, 0, 0, instance, None
            )
            self.hicon = win32gui.LoadImage(
                0, str(self.icon), win32con.IMAGE_ICON, win32api.GetSystemMetrics(win32con.SM_CXSMICON),
                win32api.GetSystemMetrics(win32con.SM_CYSMICON), win32con.LR_LOADFROMFILE
            )
            self.add_icon()
            self.ready.set()
            win32gui.PumpMessages()
        except Exception as error:
            self.error = error
            self.ready.set()
        finally:
            if self.hwnd and win32gui.IsWindow(self.hwnd):
                win32gui.DestroyWindow(self.hwnd)
            if self.hicon:
                win32gui.DestroyIcon(self.hicon)

    def add_icon(self):
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, (self.hwnd, 1, flags, CALLBACK, self.hicon, self.title))

    def menu(self, hwnd):
        menu = win32gui.CreatePopupMenu()
        try:
            win32gui.AppendMenu(menu, win32con.MF_STRING, OPEN_MENU, "打开窗口")
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            win32gui.AppendMenu(menu, win32con.MF_STRING, EXIT_MENU, "退出")
            x, y = win32gui.GetCursorPos()
            win32gui.SetForegroundWindow(hwnd)
            win32gui.TrackPopupMenu(menu, win32con.TPM_RIGHTBUTTON, x, y, 0, hwnd, None)
            win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        finally:
            win32gui.DestroyMenu(menu)

    def window_proc(self, hwnd, message, wparam, lparam):
        if message == self.taskbar_created and self.hicon:
            self.add_icon()
            return 0
        if message == SHOW:
            self.commands.put("show")
            return 0
        if message == win32con.WM_COMMAND and lparam == 0:
            item = wparam & 0xffff
            if item == OPEN_MENU:
                self.commands.put("show")
                return 0
            if item == EXIT_MENU:
                self.commands.put("exit")
                return 0
        if message == CALLBACK:
            if lparam == win32con.WM_RBUTTONUP:
                self.menu(hwnd)
            elif lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
                self.commands.put("show")
            return 0
        if message == win32con.WM_DESTROY:
            if self.hicon:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 1))
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def close(self):
        if self.hwnd:
            win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            self.thread.join(timeout=3)
