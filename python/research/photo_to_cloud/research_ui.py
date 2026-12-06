"""Tkinter commands for isolated research workers; no heavy imports in the GUI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import uuid
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from manual_controls import parse_pairs


def research_command(operation, args):
    prefix = ([sys.executable, '--research-worker'] if getattr(sys, 'frozen', False)
              else [sys.executable, '-u', str(Path(__file__).with_name('research_worker.py'))])
    return prefix + [operation, *map(str, args)]


def research_cloud(directory):
    if directory is None:
        return None
    for folder, name, status in ((directory/'merge', 'merged.ply', 'qc_passed_not_validated'),
                                 (directory, 'cleaned.ply', 'processed_not_validated'),
                                 (directory, 'merged.ply', 'qc_passed_not_validated')):
        try:
            report = json.loads((folder/'report.json').read_text(encoding='utf-8'))
            if report.get('status') == status and (folder/name).is_file():
                return folder/name
        except (OSError, ValueError, AttributeError):
            continue
    return None


class ControlPairsDialog(simpledialog.Dialog):
    def body(self, master):
        ttk.Label(master, text='Одна строка — пара одной и той же физической точки: Ax Ay Az Bx By Bz.\n4–64 пары, не в одной плоскости; десятичная точка.\nКоординаты из исходных PLY, без изменения их положения.', justify='left').pack(anchor='w', pady=6)
        self.entry = tk.Text(master, width=68, height=12, wrap='none')
        self.entry.pack(fill='both', expand=True)
        return self.entry

    def validate(self):
        try:
            self.pairs = parse_pairs(self.entry.get('1.0', 'end'))
            return True
        except ValueError as error:
            messagebox.showerror('Некорректные точки', str(error), parent=self)
            return False

    def apply(self):
        self.result = self.pairs


class ResearchMixin:
    def research_busy(self):
        return self.process or self.installing or self.detecting_hardware

    def research_destination(self, operation):
        parent = filedialog.askdirectory(title='Папка для нового результата', parent=self.root)
        return Path(parent)/f'{operation}-{uuid.uuid4().hex}' if parent else None

    def research_pick_ply(self, title):
        return filedialog.askopenfilename(title=title, filetypes=[('Binary PLY', '*.ply')], parent=self.root)

    def import_video(self):
        if self.research_busy():
            return
        source = filedialog.askopenfilename(title='Обычное перспективное видео', parent=self.root,
                    filetypes=[('Видео', '*.mp4 *.mov *.avi *.mkv'), ('Все файлы', '*')])
        if not source:
            return
        out = self.research_destination('video')
        if out is not None:
            self.start_research('video', out, [source, out])

    def import_spherical_video(self):
        if self.research_busy():
            return
        prepare = messagebox.askyesnocancel('Видео 360°',
            'Да: извлечь виртуальные кадры из ERP-видео.\nНет: экспортировать готовые кадры как COLMAP rig.\nРеконструкция пока не запускается.', parent=self.root)
        if prepare is None:
            return
        if not prepare:
            return self.export_spherical_rig()
        if not messagebox.askyesno('Видео 360°',
                'Выберите уже сшитое сферическое видео ERP 2:1.\nНе исходный INSV и не обычное видео.\nВиртуальные кадры пока не подключены к реконструкции.',
                parent=self.root):
            return
        source = filedialog.askopenfilename(title='Сшитое видео 360° (ERP 2:1)', parent=self.root,
                                           filetypes=[('Видео', '*.mp4 *.mov *.avi *.mkv')])
        if not source:
            return
        interval = simpledialog.askfloat('Интервал', 'Интервал выборки в секундах.', initialvalue=1.,
                                         minvalue=.05, parent=self.root)
        if interval is None:
            return
        size = simpledialog.askinteger('Размер кадра', 'Размер квадратного виртуального кадра в пикселях.',
                                       initialvalue=640, minvalue=16, maxvalue=2048, parent=self.root)
        if size is None:
            return
        out = self.research_destination('erp-video')
        if out is not None:
            self.start_research('erp-video',out,[source,out,'--sample-seconds',interval,'--size',size])

    def export_spherical_rig(self):
        if self.research_busy():
            return
        manifest = filedialog.askopenfilename(title='Манифест подготовленных кадров 360°', parent=self.root,
                                              filetypes=[('JSON', '*.json')])
        if not manifest:
            return
        window = simpledialog.askinteger('Окно сопоставления',
            'Количество следующих групп для сопоставления (1–10).',
            initialvalue=3,minvalue=1,maxvalue=10,parent=self.root)
        if window is None:
            return
        out = self.research_destination('erp-rig')
        if out is not None:
            self.start_research('erp-rig',out,[manifest,out,'--window',window])

    def merge_scans(self):
        if self.research_busy():
            return
        source = self.research_pick_ply('Исходное облако A (будет преобразовано)')
        if not source:
            return
        target = self.research_pick_ply('Опорное облако B (система координат результата)')
        if not target:
            return
        auto = messagebox.askyesnocancel('Регистрация', 'Да: автоматическая регистрация (известный или неизвестный масштаб).\nНет: контрольные точки или готовый JSON A → B.', parent=self.root)
        if auto is None:
            return
        distance = simpledialog.askfloat('Допуск', 'Расстояние для проверки перекрытия в единицах B (не обязательно метры).', parent=self.root, minvalue=1e-12)
        if distance is None:
            return
        fraction = simpledialog.askfloat('Перекрытие', 'Минимальное перекрытие в обе стороны (доля 0–1).', initialvalue=.3, minvalue=.01, maxvalue=1, parent=self.root)
        if fraction is None:
            return
        if auto:
            automatic_scale = messagebox.askyesnocancel('Относительный масштаб', 'Да: экспериментально оценить масштаб автоматически.\nНет: указать известный коэффициент.\nАвтоматическая оценка не определяет размеры в метрах.', parent=self.root)
            if automatic_scale is None:
                return
            if automatic_scale:
                lower = simpledialog.askfloat('Диапазон масштаба', 'Минимальный допустимый коэффициент A → B.', initialvalue=.01, minvalue=1e-12, parent=self.root)
                if lower is None:
                    return
                upper = simpledialog.askfloat('Диапазон масштаба', 'Максимальный допустимый коэффициент A → B (больше минимального).', initialvalue=max(100., lower*2), minvalue=lower, parent=self.root)
                if upper is None:
                    return
                if upper <= lower:
                    messagebox.showerror('Диапазон масштаба', 'Максимум должен быть больше минимума.', parent=self.root)
                    return
                extra = ['--auto-scale', '--min-scale', lower, '--max-scale', upper]
            else:
                scale = simpledialog.askfloat('Масштаб', 'Известный коэффициент масштаба A → B. 1 только при одинаковом масштабе.', initialvalue=1, minvalue=1e-12, parent=self.root)
                if scale is None:
                    return
                extra = ['--source-scale', scale]
        else:
            manual = messagebox.askyesnocancel('Ручная регистрация', 'Да: ввести пары XYZ.\nНет: загрузить готовый JSON преобразования.', parent=self.root)
            if manual is None:
                return
            if manual:
                pairs = ControlPairsDialog(self.root, title='Контрольные точки A → B').result
                if pairs is None:
                    return
                estimate = messagebox.askyesnocancel('Масштаб', 'Да: вычислить относительный масштаб по контрольным точкам (Sim3).\nНет: одинаковые масштабы (SE3).', parent=self.root)
                if estimate is None:
                    return
                extra = ['--control-pairs', json.dumps(pairs, allow_nan=False, separators=(',', ':'))]
                if estimate:
                    extra.append('--estimate-scale')
            else:
                transform = filedialog.askopenfilename(title='JSON преобразования именно A → B', filetypes=[('JSON', '*.json')], parent=self.root)
                if not transform:
                    return
                extra = ['--transform', transform]
        out = self.research_destination('merge')
        if out is not None:
            self.start_research('merge', out, [source, target, out, '--distance', distance, '--min-overlap', fraction, *extra])

    def export_session_project(self):
        if self.research_busy():
            return
        automatic = messagebox.askyesnocancel('Проект из PLY', 'Да: автоматически найти связи (2–8 облаков одинакового масштаба).\nНет: загрузить готовый JSON проекта.', parent=self.root)
        if automatic is None:
            return
        if automatic:
            return self.auto_session_project()
        manifest = filedialog.askopenfilename(title='JSON проекта с готовыми связями между сканами', parent=self.root,
                                              filetypes=[('JSON', '*.json')])
        if not manifest:
            return
        distance = simpledialog.askfloat('Допуск', 'Расстояние проверки в единицах опорного скана.', parent=self.root, minvalue=1e-12)
        if distance is None:
            return
        fraction = simpledialog.askfloat('Перекрытие', 'Минимальное перекрытие каждой связи в обе стороны (доля 0–1).',
                                         initialvalue=.3, minvalue=.01, maxvalue=1, parent=self.root)
        if fraction is None:
            return
        out = self.research_destination('sessions')
        if out is not None:
            self.start_research('sessions', out, [manifest, out, '--distance', distance, '--min-overlap', fraction])

    def auto_session_project(self):
        if self.research_busy():
            return
        clouds = filedialog.askopenfilenames(title='Выберите 2–8 PLY одинакового масштаба', parent=self.root,
                                              filetypes=[('Binary PLY','*.ply')])
        if not clouds:
            return
        if not 2 <= len(clouds) <= 8:
            messagebox.showerror('Количество сканов','Выберите от 2 до 8 облаков.',parent=self.root)
            return
        anchor = simpledialog.askinteger('Опорный скан',
            '\n'.join(f'{i+1}: {Path(path).name}' for i,path in enumerate(clouds)),
            initialvalue=1,minvalue=1,maxvalue=len(clouds),parent=self.root)
        if anchor is None:
            return
        clouds = [clouds[anchor-1]] + [p for i,p in enumerate(clouds) if i!=anchor-1]
        distance = simpledialog.askfloat('Допуск', 'Расстояние проверки в общих единицах облаков.',
                                         parent=self.root,minvalue=1e-12)
        if distance is None:
            return
        fraction = simpledialog.askfloat('Перекрытие','Минимальная доля перекрытия каждой пары в обе стороны.',
                                         initialvalue=.3,minvalue=.01,maxvalue=1,parent=self.root)
        if fraction is None:
            return
        translation = simpledialog.askfloat('Замыкание цикла','Допустимая ошибка смещения начала координат в общих единицах.',
                                            initialvalue=distance,minvalue=1e-12,parent=self.root)
        if translation is None:
            return
        rotation = simpledialog.askfloat('Замыкание цикла','Допустимая ошибка поворота в градусах.',
                                         initialvalue=.5,minvalue=1e-8,maxvalue=180,parent=self.root)
        if rotation is None:
            return
        weak = messagebox.askyesnocancel('Связи без замкнутого цикла','Разрешить связи без независимого цикла?\nДа: допускается цепочка сканов, нужна ручная проверка.\nНет: только граф без мостов.',parent=self.root)
        if weak is None:
            return
        optimize = messagebox.askyesnocancel('Уточнение графа', 'Оптимизировать уже согласованный граф SE3?\nДа: ограниченное уточнение всех положений, опорный скан фиксирован.\nНет: оставить исходные преобразования.', parent=self.root)
        if optimize is None:
            return
        out = self.research_destination('auto-sessions')
        if out is not None:
            args = [out,*clouds,'--distance',distance,'--min-overlap',fraction,
                    '--translation-limit',translation,'--rotation-limit-deg',rotation]
            if weak:
                args.append('--allow-bridges')
            if optimize:
                args.append('--optimize')
            self.start_research('auto-sessions',out,args)

    def cleanup_scan(self):
        if self.research_busy():
            return
        source = self.research_pick_ply('Облако для очистки (оригинал не изменится)')
        if not source:
            return
        voxel = simpledialog.askfloat('Прореживание', 'Размер вокселя в единицах облака; 0 отключает прореживание.', initialvalue=0, minvalue=0, parent=self.root)
        if voxel is None:
            return
        radius = simpledialog.askfloat('Фильтр выбросов', 'Радиус поиска соседей; 0 отключает фильтр. Может удалить мелкие детали.', initialvalue=0, minvalue=0, parent=self.root)
        if radius is None:
            return
        neighbors = 3
        if radius > 0:
            neighbors = simpledialog.askinteger('Фильтр выбросов', 'Минимальное число других точек в радиусе.', initialvalue=3, minvalue=1, parent=self.root)
            if neighbors is None:
                return
        out = self.research_destination('clean')
        if out is not None:
            self.start_research('clean', out, [source, out, '--voxel', voxel, '--radius', radius, '--min-neighbors', neighbors])

    def start_research(self, operation, out, args):
        if self.research_busy():
            return
        cancel_dir = tempfile.TemporaryDirectory(prefix='spatial-research-cancel-')
        try:
            self.process = subprocess.Popen(research_command(operation, args), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                env={**os.environ, 'PYTHONUTF8':'1'}, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError as error:
            cancel_dir.cleanup()
            messagebox.showerror('Не удалось запустить', str(error), parent=self.root)
            return
        self.cancel_dir = cancel_dir
        self.cancel_file = Path(cancel_dir.name)/'cancel'
        self.result_dir = out
        self.current_task = 'research-' + operation
        self.cancel_requested = self.close_after_cancel = False
        for button in (self.start_button, self.open_button, self.preview_button, self.mesh_button,
                       self.texture_button, self.install_button, self.install_cl_button, self.auto_button):
            button.configure(state='disabled')
        self.cancel_button.configure(state='normal')
        self.status.set('Экспериментальная обработка на CPU…')
        self.append_log(f'\nРезультат: {out}\n')
        self.progress.start(15)
        threading.Thread(target=self.consume, args=(self.process,), daemon=True).start()

    def finish_research(self, task, code):
        if self.cancel_requested or code == 130:
            self.preview_button.configure(state='disabled')
            self.status.set('Обработка остановлена. Возможны частичные файлы.')
            return
        if code == 0 and task == 'research-erp-rig':
            try:
                report = json.loads((self.result_dir/'rig_report.json').read_text(encoding='utf-8'))
                if report['status'] != 'prepared_not_reconstructed':
                    raise ValueError('missing rig export')
                self.status.set(f"Rig подготовлен: {report['groups']} групп, {report['images']} кадров. Реконструкция ещё не выполнена.")
                self.append_log(f"\nCOLMAP rig: {self.result_dir}\n")
                return
            except (OSError,ValueError,KeyError):
                pass
        if code == 0 and task == 'research-erp-video':
            try:
                manifest = json.loads((self.result_dir/'manifest.json').read_text(encoding='utf-8'))
                if manifest['status'] != 'prepared_not_reconstructed' or not (self.result_dir/'views').is_dir():
                    raise ValueError('missing prepared views')
                self.status.set(f"Подготовлено кадров 360°: {manifest['selected_frames']}. Rig-реконструкция пока не подключена.")
                self.append_log(f"\nКадры и манифест: {self.result_dir}\n")
                # Do not silently use coincident virtual cameras as independent photos.
                return
            except (OSError,ValueError,KeyError):
                pass
        if code == 0 and task == 'research-video':
            try:
                manifest = json.loads((self.result_dir/'manifest.json').read_text(encoding='utf-8'))
                count = int(manifest['selected_frames'])
                if count < 1 or not (self.result_dir/'images').is_dir():
                    raise ValueError('missing frames')
                self.images.set(str(self.result_dir/'images'))
                self.status.set(f'Извлечено кадров: {count}. Проверьте набор и запустите реконструкцию.')
                return
            except (OSError, ValueError, KeyError):
                pass
        if code == 0 and research_cloud(self.result_dir) is not None:
            self.preview_button.configure(state='normal')
            self.status.set('Облако готово для визуальной проверки; точность не подтверждена.')
            return
        self.preview_button.configure(state='disabled')
        self.status.set('Экспериментальная обработка не завершена — смотрите журнал')
        messagebox.showerror('Ошибка обработки', 'Проверьте журнал и исходные данные.', parent=self.root)
