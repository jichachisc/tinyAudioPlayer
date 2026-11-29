import queue
import threading
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Header, Footer, Label, ListView, ListItem, ProgressBar
from textual import events
from utils import scanDir
import sys
import easygui

# ★ 1. 导入你回滚后的 pygame 引擎
from musicEngine import musicEngine

# --- 自定义的歌曲列表项 ---
class SongItem(ListItem):
    def __init__(self, track_index: int, title: str, artist: str) -> None:
        super().__init__()
        self.track_index = track_index
        self._label = Label(f"{track_index + 1:02d}  {title} - {artist}", markup=False)

    def compose(self):
        yield self._label

    def set_playing(self, is_playing: bool):
        """更新这首歌是不是正在播放的状态"""
        if is_playing:
            self.add_class("playing")
        else:
            self.remove_class("playing")

# --- 适配器：把旧引擎安全地包一层，方便 UI 调用 ---
class EngineAdapter:
    def __init__(self, engine, commands):
        self.engine = engine
        self.commands = commands
        
        # ★ 替换成这个带捕获的线程
        def safe_run():
            try:
                self.engine.runCommand()
            except Exception as e:
                import traceback
                # 把报错直接写到一个文本文件里，防止被 Textual 吞掉
                with open("crash_log.txt", "w", encoding="utf-8") as f:
                    traceback.print_exc(file=f)
                raise e # 如果你在终端里跑，这会把红字打印出来
                
        self.thread = threading.Thread(target=safe_run, name="audio-engine", daemon=True)
                
        self.thread = threading.Thread(target=safe_run, name="audio-engine", daemon=True)
    def start(self):
        self.thread.start()
        self.commands.put("start") # 启动引擎自动播放

    def close(self):
        self.commands.put("stop")
        self.thread.join(timeout=2)

    # 把 UI 按键翻译成旧引擎的指令
    def toggle(self): self.commands.put("toggle")
    def next(self): self.commands.put("next_song")
    def prev(self): self.commands.put("prev_song")
    def seek(self, direction): self.commands.put("fseek" if direction > 0 else "bseek")
    def shuffle(self): self.commands.put("random")
    
    def select(self, index): 
        # 你的旧引擎如果没有 select 命令，需要去 runCommand 里加一个
        self.commands.put(("select", index))

    def snapshot(self):
        # ★ 2. 直接调用你引擎里的 snapshot 方法 (你回滚后应该有这个方法)
        # 返回的应该是一个字典，包含 index, title, artist, position, duration, playing 等
        return self.engine.snapshot()


# --- Textual UI 主体 ---
class MusicApp(App):
    TITLE = "tinyAudioPlayer - TUI"
    SUB_TITLE = "by JiChachisc"

    # 按键绑定，Textual 会自动在底部 Footer 显示
    BINDINGS = [
        Binding("space", "toggle", "播放/暂停"),
        Binding("n", "next", "下一首"),
        Binding("p", "prev", "上一首"),
        Binding("left", "seek_back", "后退 10s"),
        Binding("right", "seek_forward", "前进 10s"),
        Binding("q", "quit", "退出"),
        Binding("r", "shuffle", "随机打乱"),
    ]

    # ★ 3. CSS 布局：左边列表，右边播放器，高度自适应
    CSS = """
    Screen { background: $surface; }
    
    #body { height: 1fr; layout: horizontal; padding: 1 2; }
    
    /* 左侧列表区 */
    #list-pane { width: 40%; height: 1fr; margin-right: 1; border: round $primary; }
    #list-title { height: 1; padding: 0 1; background: $boost; text-style: bold; }
    #tracks { height: 1fr; }
    SongItem { height: 1; padding: 0 1; }
    SongItem > Label { width: 1fr; text-wrap: nowrap; text-overflow: ellipsis; }
    
    /* 右侧播放区 */
    #player { width: 60%; height: 1fr; padding: 1 2; border: round $accent; }
    #eyebrow { height: 1; color: $text-muted; }
    #title { height: auto; text-style: bold; color: $accent; margin-bottom: 1; }
    #meta { height: 1; color: $text-muted; margin-bottom: 2; }
    #time { height: 1; margin-top: 1; }
    #progress { width: 1fr; margin: 1 0; }
    
    /* 窄屏自适应：屏幕宽度小于 72 列时改为上下布局 */
    Screen.-narrow #body { layout: vertical; }
    Screen.-narrow #list-pane { width: 1fr; height: 1fr; margin: 0 0 1 0; }
    Screen.-narrow #player { width: 1fr; height: auto; }
    Screen.-narrow #meta { display: none; }

    #progress-row {
        height: 1;       /* 确保高度只有一行 */
        align: center middle;
    }
    #progress {
        width: 1fr;      /* 进度条占据剩下的所有宽度 */
        margin-right: 1; /* 给右边的文字留 1 格空隙 */
    }
    #eta-label {
        width: auto;     /* 文字宽度自适应 */
        color: $text-muted; /* 给个灰色，好看点 */
    }

    SongItem.-highlight {
        background: $primary;    /* 或者你想要的蓝色 */
        color: $text;
    }

    SongItem.playing {
        background: $success;    /* 绿色 */
        color: $text;
        text-style: bold;        /* 加粗，更显眼 */
    }
    
    /* 当光标选中了“正在播放”的那首歌时，稍微调亮一点，或者覆盖颜色 */
    SongItem.playing.-highlight {
        background: $success-darken-1; 
    }
    """

    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (72, "-wide")]

    def __init__(self, adapter, playlist_cache):
        super().__init__()
        self.player = adapter
        self.cache = playlist_cache
        self.last_index = -1
        # 记录上一次 UI 画出来的列表（或者记录列表对象的引用）
        self.last_playlist = list(self.player.engine.playlist) 
        self.last_playing_index = -1


    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="body"):
            with Vertical(id="list-pane"):
                yield Label("播放列表", id="list-title")
                # 动态生成列表项
                items = []
                for i, path in enumerate(self.player.engine.playlist):
                    # 优先从缓存拿歌名，拿不到就显示文件名
                    meta = self.cache.get(path, {})
                    title = meta.get('title', path.split('/')[-1].split('\\')[-1])
                    artist = meta.get('artist', '未知艺术家')
                    items.append(SongItem(i, title, artist))
                
                yield ListView(*items, id="tracks")
                
            with Vertical(id="player"):
                yield Label("正在播放", id="eyebrow")
                yield Label("—", id="title", markup=False)
                yield Label("—", id="meta", markup=False)
                yield Label("00:00 / 00:00", id="time")
                with Horizontal(id="progress-row"):
                    # 进度条撑满剩余空间，关掉自带的 ETA
                    yield ProgressBar(total=100, show_percentage=True, show_eta=False, id="progress")
                
                    # ★ 紧挨着右边，放我们自定义的倒计时
                    yield Label("", id="eta-label")
        yield Footer()

    def on_mount(self) -> None:
        # 启动后台音频线程
        self.player.start()
        # 聚焦到列表，允许上下键选歌
        self.query_one("#tracks", ListView).focus()
        # 每 0.1 秒刷新一次 UI
        self.set_interval(0.1, self.refresh_ui)
        self.refresh_ui()

    def on_unmount(self) -> None:
        self.player.close()

    def refresh_ui(self) -> None:
        try:
            state = self.player.snapshot()
        except Exception:
            return

        # --- 1. 检查列表是否被洗牌 ---
        if state["playlist"] != self.last_playlist:
            self.last_playlist = list(state["playlist"])
            self.rebuild_list(self.last_playlist)  # 里面已经把 index 重置为 -1 了

        # --- 2. 检查播放索引是否变了（更新左右两边） ---
        if state["index"] != self.last_index:
            self.last_index = state["index"]
            
            # A. 更新右侧文字
            self.query_one("#title", Label).update(state["title"])
            self.query_one("#meta", Label).update(f"{state['artist']} | {state.get('album', '')}")
            
            # B. 同步左侧 ListView 的光标焦点（让蓝条跟过去）
            tracks = self.query_one("#tracks", ListView)
            if tracks.index != state["index"]:
                tracks.index = state["index"]
                
            # C. 更新左侧的“正在播放”绿色高亮
            # （因为前面 rebuild_list 把 last_playing_index 设为了 -1，这里一定会触发一次）
            if self.last_playing_index != -1:
                try:
                    old_item = tracks.children[self.last_playing_index]
                    if isinstance(old_item, SongItem):
                        old_item.set_playing(False)
                except Exception: pass
                
            try:
                new_item = tracks.children[state["index"]]
                if isinstance(new_item, SongItem):
                    new_item.set_playing(True)
            except Exception: pass
                
            self.last_playing_index = state["index"]

        # --- 3. 更新进度条与时间（每 0.1 秒刷新） ---
        pos = state["position"]
        dur = state["duration"]
        percent = 0.0 if dur <= 0 else min(100.0, max(0.0, pos / dur * 100))
        
        self.query_one(ProgressBar).update(total=100, progress=percent)

        status = "播放" if state["playing"] else ("暂停" if state.get("paused") else "停止")
        pos_str = fmt_time(pos)
        dur_str = fmt_time(dur)
        self.query_one("#time", Label).update(f"[{status}] {pos_str} / {dur_str}")

        remain = max(0.0, dur - pos)
        remain_str = fmt_time(remain)
        if not state["playing"] and not state.get("paused"):
            self.query_one("#eta-label", Label).update("--:-- / --:--")
        else:
            self.query_one("#eta-label", Label).update(f"-{remain_str} / {dur_str}")
    # 列表点击/回车事件
    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, SongItem):
            self.player.select(event.item.track_index)

    # 重建列表
    def rebuild_list(self, new_playlist):
        list_view = self.query_one("#tracks", ListView)
        list_view.clear()
        
        items = []
        for i, path in enumerate(new_playlist):
            meta = self.cache.get(path, {})
            title = meta.get('title', path.split('/')[-1].split('\\')[-1])
            artist = meta.get('artist', '未知艺术家')
            items.append(SongItem(i, title, artist))
            
        list_view.extend(items)
        
        # 重建后，强制把记录的旧变量作废
        self.last_playing_index = -1
        self.last_index = -1
    
    # 按键动作映射
    def action_toggle(self): self.player.toggle()
    def action_next(self): self.player.next()
    def action_prev(self): self.player.prev()
    def action_seek_back(self): self.player.seek(-1)
    def action_seek_forward(self): self.player.seek(1)
    def action_shuffle(self): self.player.shuffle()
    def action_quit(self): self.exit()

# 辅助函数：秒转时间
def fmt_time(seconds):
    total = max(0, int(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


# --- 启动入口 ---
if __name__ == "__main__":
    # 在进入 TUI 之前，弹窗选目录
    dir_path = easygui.diropenbox(
        msg="选择媒体库目录",
        title="tinyAudioPlayer TUI 启动器",
        default="./"
    )
    
    # 如果用户点了取消，直接退出
    if not dir_path:
        print("未选择目录，程序退出。")
        exit()

    # 扫描目录
    playlist = scanDir(dir_path)
    if not playlist:
        print("所选目录没有找到音频文件。")
        exit()
    
        # 初始化引擎
    Qevent = queue.Queue()
    engine = musicEngine(playlist, Qevent, dir_path)
    
    # 加载第一首歌
    engine.loadSong(playlist[0])

    # 启动 TUI
    adapter = EngineAdapter(engine, Qevent)
    app = MusicApp(adapter, getattr(engine, 'cache', {}))
    app.run()