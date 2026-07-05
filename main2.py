import os
import json
import time
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
import pygame
from pydub import AudioSegment

# 初始化 pygame 混音器
pygame.mixer.init()

class AudioSplitterApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("音频打点分割工具")
        self.geometry("800x500")
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        # 状态变量
        self.audio_path = None
        self.audio_filename = None
        self.audio_duration = 0.0
        self.is_playing = False
        self.play_start_clock = 0.0
        self.play_start_offset = 0.0
        self.markers = []  # 存储标记点时间(秒)
        self.marker_widgets = []

        # 布局配置
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.create_left_panel()
        self.create_right_panel()

        # 绑定全局空格键
        self.bind("<space>", self.on_space_press)

        # 开启UI刷新
        self.update_progress()

    def create_left_panel(self):
        self.left_frame = ctk.CTkFrame(self, corner_radius=10)
        self.left_frame.grid(row=0, column=0, padx=10, pady=10, sticky="nsew")
        self.left_frame.grid_columnconfigure(0, weight=1)
        self.left_frame.grid_rowconfigure(3, weight=1)

        # 顶部：上传与文件名
        self.btn_upload = ctk.CTkButton(self.left_frame, text="上传音频", command=self.upload_audio)
        self.btn_upload.grid(row=0, column=0, padx=20, pady=(20, 5), sticky="ew")
        
        self.lbl_filename = ctk.CTkLabel(self.left_frame, text="未加载音频", text_color="gray")
        self.lbl_filename.grid(row=1, column=0, padx=20, pady=5)

        # 中部：播放控制
        self.btn_play = ctk.CTkButton(self.left_frame, text="播放", command=self.toggle_play, state="disabled", height=40, font=ctk.CTkFont(size=16))
        self.btn_play.grid(row=2, column=0, padx=20, pady=10, sticky="ew")

        # 底部：进度条与时间
        self.progress_frame = ctk.CTkFrame(self.left_frame, fg_color="transparent")
        self.progress_frame.grid(row=4, column=0, padx=20, pady=20, sticky="ew")
        self.progress_frame.grid_columnconfigure(0, weight=1)

        self.progress_bar = ctk.CTkProgressBar(self.progress_frame)
        self.progress_bar.set(0)
        self.progress_bar.grid(row=0, column=0, sticky="ew")

        self.lbl_time = ctk.CTkLabel(self.progress_frame, text="00:00 / 00:00", font=ctk.CTkFont(family="Consolas", size=14))
        self.lbl_time.grid(row=1, column=0, pady=(10, 0))

        # 导出按钮
        self.btn_export = ctk.CTkButton(self.left_frame, text="分割导出", command=self.export_segments, state="disabled", fg_color="green", hover_color="darkgreen")
        self.btn_export.grid(row=5, column=0, padx=20, pady=(0, 20), sticky="ew")

    def create_right_panel(self):
        self.right_frame = ctk.CTkFrame(self, corner_radius=10)
        self.right_frame.grid(row=0, column=1, padx=(0, 10), pady=10, sticky="nsew")
        self.right_frame.grid_rowconfigure(1, weight=1)
        self.right_frame.grid_columnconfigure(0, weight=1)

        self.lbl_markers_title = ctk.CTkLabel(self.right_frame, text="标记点列表", font=ctk.CTkFont(size=16, weight="bold"))
        self.lbl_markers_title.grid(row=0, column=0, padx=20, pady=20)

        self.scrollable_markers = ctk.CTkScrollableFrame(self.right_frame)
        self.scrollable_markers.grid(row=1, column=0, padx=10, pady=(0, 10), sticky="nsew")
        
        self.lbl_hint = ctk.CTkLabel(self.scrollable_markers, text="播放时按【空格键】打点\n右键可删除标记", text_color="gray")
        self.lbl_hint.pack(pady=20)

    def upload_audio(self):
        file_path = filedialog.askopenfilename(filetypes=[("音频文件", "*.mp3 *.wav")])
        if not file_path:
            return

        # 停止当前播放
        if self.is_playing:
            self.toggle_play()

        self.audio_path = file_path
        self.audio_filename = os.path.basename(file_path)
        
        try:
            # 使用pydub获取时长
            audio = AudioSegment.from_file(file_path)
            self.audio_duration = len(audio) / 1000.0
        except Exception as e:
            messagebox.showerror("错误", f"加载音频失败，请检查FFmpeg是否正确安装。\n{e}")
            return

        self.lbl_filename.configure(text=self.audio_filename, text_color="white")
        self.btn_play.configure(state="normal")
        self.btn_export.configure(state="normal")
        
        # 重置状态
        self.play_start_offset = 0.0
        self.progress_bar.set(0)
        self.update_time_label(0.0)
        self.clear_markers()

        # 加载到pygame
        pygame.mixer.music.load(file_path)

    def toggle_play(self):
        if not self.audio_path:
            return

        if self.is_playing:
            # 暂停
            pygame.mixer.music.pause()
            self.play_start_offset = self.get_current_time()
            self.is_playing = False
            self.btn_play.configure(text="播放")
        else:
            # 播放
            if self.play_start_offset >= self.audio_duration:
                self.play_start_offset = 0.0
                pygame.mixer.music.play(start=self.play_start_offset)
            else:
                # pygame 没有 resume 函数，如果是暂停状态用 unpause
                if self.play_start_offset > 0 and pygame.mixer.music.get_pos() != -1:
                    pygame.mixer.music.unpause()
                else:
                    pygame.mixer.music.play(start=self.play_start_offset)
            
            self.play_start_clock = time.time()
            self.is_playing = True
            self.btn_play.configure(text="暂停")

    def on_space_press(self, event):
        # 防止按钮聚焦时按空格触发点击
        focused = self.focus_get()
        if isinstance(focused, ctk.CTkButton):
            return

        if not self.audio_path or not self.is_playing:
            return

        current_time = self.get_current_time()
        self.markers.append(current_time)
        self.markers.sort()
        self.refresh_marker_list()

    def get_current_time(self):
        if not self.is_playing:
            return self.play_start_offset
        elapsed = time.time() - self.play_start_clock
        return min(self.play_start_offset + elapsed, self.audio_duration)

    def update_progress(self):
        if self.is_playing and self.audio_duration > 0:
            current_time = self.get_current_time()
            
            # 播放结束自动重置
            if current_time >= self.audio_duration:
                self.is_playing = False
                self.play_start_offset = 0.0
                self.btn_play.configure(text="播放")
                self.progress_bar.set(0)
                self.update_time_label(0.0)
            else:
                self.progress_bar.set(current_time / self.audio_duration)
                self.update_time_label(current_time)

        self.after(100, self.update_progress)

    def update_time_label(self, current):
        fmt = lambda x: time.strftime('%M:%S', time.gmtime(x))
        self.lbl_time.configure(text=f"{fmt(current)} / {fmt(self.audio_duration)}")

    def refresh_marker_list(self):
        self.clear_markers()
        for i, t in enumerate(self.markers):
            row_frame = ctk.CTkFrame(self.scrollable_markers, fg_color="gray20", corner_radius=5)
            row_frame.pack(fill="x", pady=2, padx=2)
            
            text = f"#{i+1} - {time.strftime('%M:%S', time.gmtime(t))}"
            lbl = ctk.CTkLabel(row_frame, text=text, anchor="w")
            lbl.pack(side="left", padx=10, pady=5)
            
            # 绑定右键删除
            lbl.bind("<Button-3>", lambda e, idx=i: self.delete_marker(idx))
            row_frame.bind("<Button-3>", lambda e, idx=i: self.delete_marker(idx))

    def delete_marker(self, index):
        if 0 <= index < len(self.markers):
            del self.markers[index]
            self.refresh_marker_list()

    def clear_markers(self):
        for widget in self.scrollable_markers.winfo_children():
            if widget != self.lbl_hint:
                widget.destroy()
        if not self.markers:
            self.lbl_hint.pack(pady=20)

    def export_segments(self):
        if not self.audio_path:
            return
            
        if not self.markers:
            messagebox.showwarning("提示", "未检测到标记点，请先打点")
            return

        export_dir = filedialog.askdirectory(title="选择导出文件夹")
        if not export_dir:
            return

        try:
            audio = AudioSegment.from_file(self.audio_path)
            self.markers.sort()
            
            # 构造切割点
            cut_points_ms = [0] + [m * 1000 for m in self.markers] + [len(audio)]
            
            segments_info = []
            for i in range(len(cut_points_ms) - 1):
                start_ms = cut_points_ms[i]
                end_ms = cut_points_ms[i+1]
                segment_audio = audio[start_ms:end_ms]
                
                seg_filename = f"片段_{i+1:02d}.wav"
                seg_filepath = os.path.join(export_dir, seg_filename)
                
                # 导出WAV
                segment_audio.export(seg_filepath, format="wav")
                
                segments_info.append({
                    "index": i + 1,
                    "start": round(start_ms / 1000.0, 2),
                    "end": round(end_ms / 1000.0, 2),
                    "duration": round((end_ms - start_ms) / 1000.0, 2),
                    "file": seg_filename
                })

            metadata = {
                "source_file": self.audio_filename,
                "total_duration": self.audio_duration,
                "markers": [round(m, 2) for m in self.markers],
                "segments": segments_info
            }

            json_path = os.path.join(export_dir, "segments_metadata.json")
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(metadata, f, ensure_ascii=False, indent=2)

            messagebox.showinfo("成功", f"成功分割为 {len(segments_info)} 个片段，并生成了JSON元数据文件！\n保存路径: {export_dir}")

        except Exception as e:
            messagebox.showerror("导出失败", str(e))

if __name__ == "__main__":
    app = AudioSplitterApp()
    app.mainloop()