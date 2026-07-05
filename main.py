"""
方言ASR语料采集工具（常驻音频流版）
功能：脚本导入、逐条录制、高保真24bit/48kHz单声道录音、
     自动保存与断点续录、元数据注入WAV头及JSON索引
"""

import os
import json
import wave
import struct
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

import pyaudio
import customtkinter as ctk
from tkinter import filedialog, messagebox

# -------------------------- 全局配置常量 --------------------------
CONFIG_PATH = Path.home() / ".dialect_asr_config.json"
PROGRESS_FILENAME = "progress.json"
TEMP_AUDIO_NAME = ".temp_audio.wav"
AGE_OPTIONS = ["年轻人", "中年人", "老年人"]
SAMPLE_RATE = 48000
BIT_DEPTH = 24
CHANNELS = 1
CHUNK = 1024

# -------------------------- 工具函数 --------------------------
def get_date_str():
    return datetime.now().strftime("%Y%m%d")

def get_timestamp_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def load_config():
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            pass
    return {}

def save_config(config_dict):
    try:
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(config_dict, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"警告：无法保存配置文件 - {e}")

def safe_mkdir(path):
    Path(path).mkdir(parents=True, exist_ok=True)

def is_wav_valid(filepath):
    if not os.path.isfile(filepath) or os.path.getsize(filepath) == 0:
        return False
    try:
        with wave.open(filepath, 'rb') as wf:
            return wf.getnframes() > 0
    except:
        return False

# -------------------------- 元数据写入WAV（LIST/INFO块） --------------------------
def add_info_chunk_to_wav(wav_path, text, age_group, end_time):
    temp_path = wav_path + ".tmp"
    try:
        with open(wav_path, 'rb') as fin, open(temp_path, 'wb') as fout:
            riff_id = fin.read(4)
            if riff_id != b'RIFF':
                raise ValueError("无效的WAV文件：缺少RIFF标识")
            file_size = struct.unpack('<I', fin.read(4))[0]
            wave_id = fin.read(4)
            if wave_id != b'WAVE':
                raise ValueError("无效的WAV文件：缺少WAVE标识")

            chunks = []
            data_chunk = None
            while True:
                chunk_id = fin.read(4)
                if len(chunk_id) < 4:
                    break
                chunk_size = struct.unpack('<I', fin.read(4))[0]
                if chunk_id == b'data':
                    data_pos = fin.tell()
                    data_size = chunk_size
                    data_chunk = (chunk_id, chunk_size, data_pos)
                    fin.seek(chunk_size, 1)
                    break
                else:
                    chunk_data = fin.read(chunk_size)
                    chunks.append((chunk_id, chunk_size, chunk_data))

            if data_chunk is None:
                raise ValueError("未找到data块")

            def make_info_field(field_id, text_bytes):
                field_data = text_bytes + b'\x00'
                if len(field_data) % 2:
                    field_data += b'\x00'
                size = len(field_data)
                return field_id + struct.pack('<I', size) + field_data

            icrd_bytes = end_time.encode('utf-8')
            icmt_bytes = text.encode('utf-8')
            iart_bytes = age_group.encode('utf-8')

            info_fields = (make_info_field(b'ICRD', icrd_bytes) +
                           make_info_field(b'ICMT', icmt_bytes) +
                           make_info_field(b'IART', iart_bytes))
            list_data = b'INFO' + info_fields
            list_chunk = b'LIST' + struct.pack('<I', len(list_data)) + list_data

            fmt_chunk = b''
            other_chunks = b''
            for cid, csize, cdata in chunks:
                chunk_bytes = cid + struct.pack('<I', csize) + cdata
                if cid == b'fmt ':
                    fmt_chunk = chunk_bytes
                else:
                    other_chunks += chunk_bytes

            new_file_size = 4 + len(fmt_chunk) + len(other_chunks) + len(list_chunk) + 8 + data_size
            fout.write(b'RIFF')
            fout.write(struct.pack('<I', new_file_size - 8))
            fout.write(b'WAVE')
            fout.write(fmt_chunk)
            fout.write(other_chunks)
            fout.write(list_chunk)
            fout.write(data_chunk[0])
            fout.write(struct.pack('<I', data_size))

            with open(wav_path, 'rb') as fin_data:
                fin_data.seek(data_pos)
                remaining = data_size
                while remaining > 0:
                    chunk = fin_data.read(min(8192, remaining))
                    if not chunk:
                        break
                    fout.write(chunk)
                    remaining -= len(chunk)

        shutil.move(temp_path, wav_path)
    except Exception as e:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise e

# -------------------------- 主应用类 --------------------------
class DialectRecorder(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("方言ASR语料采集工具")
        self.geometry("1000x700")
        self.minsize(800, 600)

        # 脚本数据
        self.scripts = []
        self.current_index = 0
        self.total_count = 0
        self.project_name = "采集"
        self.output_dir = ""
        self.base_output_dir = ""

        # 录音相关变量（核心改动：流常驻，文件动态启停）
        self.is_recording = False          # 是否正在向文件写入数据
        self.has_recorded = False          # 停止后是否为有效录音
        self.temp_audio_path = ""          # 临时文件路径
        self.wave_file = None              # 当前打开的WAV写入句柄（None表示不写入）
        self.record_lock = threading.Lock()
        self._exit_event = threading.Event()
        self.audio_stream = None
        self.audio_thread = None
        self.pa = None

        # 配置加载
        self.config = load_config()
        self.last_age = self.config.get("last_age", "年轻人")
        self.last_base_dir = self.config.get("last_base_dir", str(Path.home() / "DialectRecordings"))

        # 项目初始化与断点续录
        self.setup_project_and_progress()

        # 构建界面
        self.setup_ui()
        self.refresh_ui_state()

        # 绑定窗口关闭事件
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    # -------------------------- 项目初始化与进度 --------------------------
    def setup_project_and_progress(self):
        progress_file = None
        existing_project = None
        for root, dirs, files in os.walk(self.last_base_dir):
            if PROGRESS_FILENAME in files:
                progress_file = os.path.join(root, PROGRESS_FILENAME)
                existing_project = root
                break

        if progress_file and os.path.isfile(progress_file):
            try:
                with open(progress_file, 'r', encoding='utf-8') as f:
                    progress_data = json.load(f)
                if progress_data.get("current_index", 0) < progress_data.get("total_count", 0):
                    choice = messagebox.askyesno("断点续录", "检测到未完成的采集任务，是否继续？")
                    if choice:
                        self.load_progress(progress_data, existing_project)
                        return
                    else:
                        os.remove(progress_file)
            except Exception as e:
                print(f"进度文件损坏: {e}")

        self.show_project_settings()

    def show_project_settings(self):
        dialog = ctk.CTkInputDialog(text="请输入项目名称：", title="新采集任务")
        name = dialog.get_input()
        self.project_name = name.strip() if name else "采集"

        base_dir = filedialog.askdirectory(title="选择音频输出基础目录", initialdir=self.last_base_dir)
        if not base_dir:
            base_dir = self.last_base_dir
        self.base_output_dir = base_dir
        self.config["last_base_dir"] = base_dir
        self.config["last_project_name"] = self.project_name
        save_config(self.config)

        date_str = get_date_str()
        self.output_dir = os.path.join(self.base_output_dir, f"{date_str}_{self.project_name}")
        safe_mkdir(self.output_dir)

        self.scripts = []
        self.current_index = 0
        self.total_count = 0
        self.save_progress()

    def load_progress(self, progress_data, project_dir):
        self.scripts = progress_data.get("scripts", [])
        self.current_index = progress_data.get("current_index", 0)
        self.total_count = len(self.scripts)
        self.project_name = progress_data.get("project_name", "采集")
        self.output_dir = project_dir
        self.base_output_dir = os.path.dirname(project_dir)

        adjusted_index = self.current_index
        while adjusted_index < self.total_count:
            expected_file = os.path.join(self.output_dir, f"{get_date_str()}_{adjusted_index+1:04d}.wav")
            if is_wav_valid(expected_file):
                adjusted_index += 1
            else:
                break
        self.current_index = adjusted_index
        self.save_progress()
        messagebox.showinfo("恢复完成", f"已恢复至第 {self.current_index+1} 条，继续录制。")

    def save_progress(self):
        progress_path = os.path.join(self.output_dir, PROGRESS_FILENAME)
        data = {
            "project_name": self.project_name,
            "current_index": self.current_index,
            "total_count": self.total_count,
            "scripts": self.scripts,
        }
        try:
            safe_mkdir(self.output_dir)
            with open(progress_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            messagebox.showerror("错误", f"无法保存进度文件：{e}")

    # -------------------------- 界面构建 --------------------------
    def setup_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=0)

        # 顶部工具栏
        self.top_frame = ctk.CTkFrame(self)
        self.top_frame.grid(row=0, column=0, padx=10, pady=(10, 0), sticky="ew")
        self.top_frame.grid_columnconfigure(1, weight=1)

        self.btn_import = ctk.CTkButton(self.top_frame, text="导入脚本", command=self.import_scripts, width=100)
        self.btn_import.grid(row=0, column=0, padx=5, pady=5)

        self.lbl_project = ctk.CTkLabel(self.top_frame, text=f"项目：{self.project_name} | 输出：{self.output_dir}", anchor="w")
        self.lbl_project.grid(row=0, column=1, padx=10, pady=5, sticky="w")

        self.lbl_progress = ctk.CTkLabel(self.top_frame, text="进度：0 / 0", font=("", 14, "bold"))
        self.lbl_progress.grid(row=0, column=2, padx=10, pady=5)

        # 中间脚本显示
        self.mid_frame = ctk.CTkFrame(self)
        self.mid_frame.grid(row=1, column=0, padx=10, pady=10, sticky="nsew")
        self.mid_frame.grid_rowconfigure(0, weight=1)
        self.mid_frame.grid_columnconfigure(0, weight=1)

        self.lbl_script = ctk.CTkLabel(self.mid_frame, text="请导入脚本", font=("微软雅黑", 36),
                                       wraplength=700, anchor="center", justify="center")
        self.lbl_script.grid(row=0, column=0, padx=20, pady=20, sticky="nsew")

        self.lbl_rec_status = ctk.CTkLabel(self.mid_frame, text="", font=("", 16), text_color="red")
        self.lbl_rec_status.place(relx=0.95, rely=0.05, anchor="ne")

        # 底部控制栏
        self.bottom_frame = ctk.CTkFrame(self)
        self.bottom_frame.grid(row=2, column=0, padx=10, pady=(0, 10), sticky="ew")
        self.bottom_frame.grid_columnconfigure((0,1,2,3,4,5), weight=1)

        ctk.CTkLabel(self.bottom_frame, text="录音人年龄段：").grid(row=0, column=0, padx=5, pady=10, sticky="e")
        self.age_var = ctk.StringVar(value=self.last_age)
        self.age_menu = ctk.CTkOptionMenu(self.bottom_frame, values=AGE_OPTIONS, variable=self.age_var, width=120)
        self.age_menu.grid(row=0, column=1, padx=5, pady=10, sticky="w")

        self.btn_start = ctk.CTkButton(self.bottom_frame, text="开始录音", command=self.start_recording,
                                       width=120, fg_color="#28a745", hover_color="#218838")
        self.btn_start.grid(row=0, column=2, padx=5, pady=10)

        self.btn_stop = ctk.CTkButton(self.bottom_frame, text="停止录音", command=self.stop_recording,
                                      width=120, state="disabled", fg_color="#dc3545", hover_color="#c82333")
        self.btn_stop.grid(row=0, column=3, padx=5, pady=10)

        self.btn_next = ctk.CTkButton(self.bottom_frame, text="下一条 (保存)", command=self.save_and_next,
                                      width=120, state="disabled")
        self.btn_next.grid(row=0, column=4, padx=5, pady=10)

        self.btn_rerecord = ctk.CTkButton(self.bottom_frame, text="重录当前条", command=self.re_record,
                                          width=120, state="disabled", fg_color="#ffc107", hover_color="#e0a800")
        self.btn_rerecord.grid(row=0, column=5, padx=5, pady=10)

    # -------------------------- 脚本导入 --------------------------
    def import_scripts(self):
        if self.is_recording:
            messagebox.showwarning("提示", "请先停止录音")
            return
        if self.total_count > 0 and self.current_index < self.total_count:
            ok = messagebox.askyesno("导入新脚本", "导入新脚本将重置当前进度，是否继续？")
            if not ok:
                return

        file_path = filedialog.askopenfilename(title="选择UTF-8编码的文本文件",
                                               filetypes=[("Text files", "*.txt"), ("All files", "*.*")])
        if not file_path:
            return

        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                lines = [line.strip() for line in f if line.strip()]
            if not lines:
                messagebox.showerror("错误", "文件中没有有效内容")
                return
            self.scripts = lines
            self.total_count = len(lines)
            self.current_index = 0
            self.save_progress()
            self.update_script_display()
            self.refresh_ui_state()
            messagebox.showinfo("成功", f"已导入 {self.total_count} 条脚本")
        except Exception as e:
            messagebox.showerror("导入失败", f"读取文件出错：{e}")

    # -------------------------- 常驻音频流管理（升级核心） --------------------------
    def _initialize_audio_stream(self):
        """初始化常驻音频流，首次录音时调用，或启动时预加载"""
        if self.audio_stream is not None:
            return True
        try:
            self.pa = pyaudio.PyAudio()
            self.audio_stream = self.pa.open(
                format=pyaudio.paInt24,
                channels=CHANNELS,
                rate=SAMPLE_RATE,
                input=True,
                frames_per_buffer=CHUNK
            )
            self._exit_event.clear()
            self.audio_thread = threading.Thread(target=self._audio_read_loop, daemon=True)
            self.audio_thread.start()
            return True
        except Exception as e:
            self.audio_stream = None
            messagebox.showerror("音频设备错误", f"无法初始化音频输入：{e}\n请检查麦克风权限或设备是否支持24bit/48kHz。")
            return False

    def _audio_read_loop(self):
        """后台常驻线程：持续从音频流读取数据，根据 wave_file 决定写入或丢弃"""
        while not self._exit_event.is_set():
            try:
                data = self.audio_stream.read(CHUNK, exception_on_overflow=False)
            except Exception as e:
                # 设备异常时可短暂休眠，避免死循环
                time.sleep(0.1)
                continue

            with self.record_lock:
                if self.wave_file is not None:
                    try:
                        self.wave_file.writeframes(data)
                    except:
                        pass  # 写入失败忽略，避免线程崩溃

    def _close_audio_stream(self):
        """关闭常驻流及线程，程序退出时调用"""
        self._exit_event.set()
        if self.audio_thread and self.audio_thread.is_alive():
            self.audio_thread.join(timeout=2)
        if self.audio_stream:
            self.audio_stream.stop_stream()
            self.audio_stream.close()
            self.audio_stream = None
        if self.pa:
            self.pa.terminate()
            self.pa = None

    # -------------------------- 录音控制（文件级启停） --------------------------
    def start_recording(self):
        """开始写入音频数据到临时WAV文件"""
        if self.total_count == 0:
            messagebox.showwarning("提示", "请先导入脚本")
            return
        if self.is_recording:
            return

        # 若音频流未初始化，则首次初始化
        if not self._initialize_audio_stream():
            return

        self.temp_audio_path = os.path.join(self.output_dir, TEMP_AUDIO_NAME)
        try:
            wf = wave.open(self.temp_audio_path, 'wb')
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(3)  # 24bit
            wf.setframerate(SAMPLE_RATE)

            with self.record_lock:
                self.wave_file = wf

            self.is_recording = True
            self.has_recorded = False
            self.refresh_ui_state()
            self.blink_indicator(True)
        except Exception as e:
            messagebox.showerror("错误", f"无法创建录音文件：{e}")

    def stop_recording(self):
        """停止写入，关闭当前文件，但音频流保持运行"""
        if not self.is_recording:
            return

        self.is_recording = False
        self.blink_indicator(False)

        with self.record_lock:
            if self.wave_file:
                self.wave_file.close()
                self.wave_file = None

        self.has_recorded = True
        self.refresh_ui_state()

    # -------------------------- 下一条 / 重录 --------------------------
    def save_and_next(self):
        if self.is_recording:
            messagebox.showwarning("提示", "请先停止录音")
            return

        if not self.has_recorded:
            answer = messagebox.askyesno("警告", "当前条未录音，确定跳过吗？")
            if not answer:
                return
            if self.temp_audio_path and os.path.exists(self.temp_audio_path):
                os.remove(self.temp_audio_path)
        else:
            try:
                self.save_current_audio()
            except Exception as e:
                messagebox.showerror("保存失败", f"音频保存出错：{e}")
                return

        if self.current_index < self.total_count - 1:
            self.current_index += 1
        else:
            messagebox.showinfo("完成", "所有脚本已录制完毕！")
            self.current_index = self.total_count

        self.has_recorded = False
        self.temp_audio_path = ""
        self.save_progress()
        self.update_script_display()
        self.refresh_ui_state()

    def re_record(self):
        if self.is_recording:
            return
        if self.temp_audio_path and os.path.exists(self.temp_audio_path):
            os.remove(self.temp_audio_path)
        self.has_recorded = False
        self.temp_audio_path = ""
        self.refresh_ui_state()
        messagebox.showinfo("重录", "已清除录音，请重新录制本条")

    def save_current_audio(self):
        if not self.temp_audio_path or not os.path.exists(self.temp_audio_path):
            raise FileNotFoundError("临时录音文件不存在")

        date_str = get_date_str()
        idx_str = f"{self.current_index + 1:04d}"
        filename = f"{date_str}_{idx_str}.wav"
        dest_path = os.path.join(self.output_dir, filename)

        shutil.copy2(self.temp_audio_path, dest_path)

        text = self.scripts[self.current_index]
        age_group = self.age_var.get()
        end_time = get_timestamp_str()

        add_info_chunk_to_wav(dest_path, text, age_group, end_time)

        json_path = os.path.join(self.output_dir, f"{date_str}_metadata.json")
        record = {
            "text": text,
            "end_time": end_time,
            "relative_path": filename,
            "age_group": age_group
        }
        if os.path.exists(json_path):
            with open(json_path, 'r+', encoding='utf-8') as f:
                try:
                    data = json.load(f)
                except:
                    data = []
                data.append(record)
                f.seek(0)
                f.truncate()
                json.dump(data, f, ensure_ascii=False, indent=2)
        else:
            with open(json_path, 'w', encoding='utf-8') as f:
                json.dump([record], f, ensure_ascii=False, indent=2)

        os.remove(self.temp_audio_path)
        self.config["last_age"] = age_group
        save_config(self.config)

    # -------------------------- UI刷新与辅助 --------------------------
    def update_script_display(self):
        if self.scripts and self.current_index < self.total_count:
            text = self.scripts[self.current_index]
            self.lbl_script.configure(text=text)
        else:
            self.lbl_script.configure(text="无脚本或已完成")

        progress_text = f"进度：{self.current_index + 1 if self.current_index < self.total_count else self.total_count} / {self.total_count}"
        self.lbl_progress.configure(text=progress_text)

    def refresh_ui_state(self):
        if self.is_recording:
            self.btn_start.configure(state="disabled")
            self.btn_stop.configure(state="normal")
            self.btn_next.configure(state="disabled")
            self.btn_rerecord.configure(state="disabled")
        else:
            can_record = self.total_count > 0 and self.current_index < self.total_count
            self.btn_start.configure(state="normal" if can_record else "disabled")
            self.btn_stop.configure(state="disabled")
            self.btn_next.configure(state="normal" if self.total_count > 0 else "disabled")
            self.btn_rerecord.configure(state="normal" if self.has_recorded else "disabled")

        if self.current_index >= self.total_count and self.total_count > 0:
            self.btn_start.configure(state="disabled")
            self.btn_next.configure(state="disabled")
            self.btn_rerecord.configure(state="disabled")

        self.update_script_display()

    def blink_indicator(self, start):
        if start:
            def _blink():
                if not self.is_recording:
                    self.lbl_rec_status.configure(text="")
                    return
                current = self.lbl_rec_status.cget("text")
                self.lbl_rec_status.configure(text="🔴 录音中..." if current == "" else "")
                self.after(500, _blink)
            _blink()
        else:
            self.lbl_rec_status.configure(text="")

    # -------------------------- 退出清理 --------------------------
    def destroy(self):
        if self.is_recording:
            if messagebox.askyesno("退出", "正在录音，确定退出吗？"):
                self.stop_recording()
            else:
                return

        self._close_audio_stream()          # 释放常驻音频流
        self.config["last_age"] = self.age_var.get()
        save_config(self.config)
        super().destroy()

# -------------------------- 入口 --------------------------
if __name__ == "__main__":
    ctk.set_appearance_mode("System")
    ctk.set_default_color_theme("blue")
    app = DialectRecorder()
    app.mainloop()