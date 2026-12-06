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


def dense_job_command(operation, args, cancel_file):
    prefix = ([sys.executable, '--dense-job'] if getattr(sys, 'frozen', False)
              else [sys.executable, '-u', str(Path(__file__).with_name('portable_dense.py'))])
    return prefix + [operation, *map(str, args), '--cancel-file', str(cancel_file)]


def shard_command(args,cancel_file):
    prefix = ([sys.executable,'--initial-depth-shard'] if getattr(sys,'frozen',False)
              else [sys.executable,'-u',str(Path(__file__).with_name('initial_depth_shards.py'))])
    return prefix + ['coordinate',*map(str,args),'--cancel-file',str(cancel_file)]


def distributed_report(directory):
    report = dense_job_report(directory,result=True)
    if report is None:
        return None
    try:
        path = directory/'coordinator.json'
        if path.stat().st_size>64*1024**2:
            return None
        summary = json.loads(path.read_text(encoding='utf-8'))
        if (summary.get('schema')!='spatial.photo.distributed-depth-coordinator.v1'
                or summary.get('experimental') is not True
                or summary.get('job_id')!=report['job_id']
                or not isinstance(report.get('plan_id'),str)
                or summary.get('plan_id')!=report['plan_id']
                or summary.get('point_count')!=report['point_count']
                or type(summary.get('shard_count')) is not int or summary['shard_count']<1):
            return None
        return summary
    except (OSError,ValueError,AttributeError):
        return None


def dense_job_report(directory, *, result=False):
    if directory is None:
        return None
    try:
        path = directory / ('result.json' if result else 'job.json')
        if path.stat().st_size > 64 * 1024**2:
            return None
        report = json.loads(path.read_text(encoding='utf-8'))
        schema = 'spatial.photo.portable-dense.v1' + ('.result' if result else '')
        if report.get('schema') != schema or not isinstance(report.get('job_id'), str):
            return None
        if result:
            if type(report.get('point_count')) is not int or report['point_count'] < 1 or not (directory/'dense.ply').is_file():
                return None
        elif not (directory/'workspace').is_dir():
            return None
        return report
    except (OSError, ValueError, AttributeError):
        return None


def android_report(directory):
    if directory is None:
        return None
    try:
        report = json.loads((directory/'import_report.json').read_text(encoding='utf-8'))
        if (report.get('format') != 'spatial-capture-import-report'
                or report.get('core_imported') is not False
                or type(report.get('frames')) is not int or report['frames'] < 0
                or type(report.get('points')) is not int or report['points'] < 0
                or not (directory/'trajectory.json').is_file()
                or not (directory/'images').is_dir()
                or not (directory/'cloud.ply').is_file()):
            return None
        return report
    except (OSError, ValueError, AttributeError):
        return None


def android_cloud(directory):
    report = android_report(directory)
    if report is not None and report['points'] > 0:
        return directory/'cloud.ply'
    return None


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


class DistributedSettingsDialog(simpledialog.Dialog):
    """Session-only configuration, never show pairing secrets in the node list."""
    def __init__(self,parent,codes,threads):
        self.codes = []
        self.default_threads = threads
        from lan_features import Pairing
        seen = set()
        for code in codes:
            if not code:
                continue
            try:
                pairing = Pairing.parse(code)
            except Exception:
                continue
            endpoint = (pairing.host,pairing.port)
            if endpoint not in seen:
                self.codes.append(code)
                seen.add(endpoint)
        super().__init__(parent,title="Распределённое плотное облако · эксперимент")

    def body(self,master):
        ttk.Label(master,text="Выберите исходные фото или готовое плотное задание.\n"
                  "Нужен одинаковый модифицированный CPU OpenMVS на всех ПК.\n"
                  "На узлах: START_SECOND_PC.bat --shard-openmvs-dir <путь>\n"
                  "Этот режим ещё не прошёл полную нативную приёмку.",
                  justify="left",wraplength=550).pack(anchor="w",pady=(0,8))
        self.job,self.engine = tk.StringVar(master),tk.StringVar(master)
        self.source_mode = tk.StringVar(master,value="photos")
        self.quality = tk.StringVar(master,value="fast")
        source_row = ttk.Frame(master)
        source_row.pack(fill="x")
        ttk.Radiobutton(source_row,text="Исходные фотографии",variable=self.source_mode,value="photos").pack(side="left")
        ttk.Radiobutton(source_row,text="Готовое задание",variable=self.source_mode,value="job").pack(side="left",padx=8)
        ttk.Label(master,text="Качество для исходных фото:").pack(anchor="w")
        ttk.Combobox(master,textvariable=self.quality,values=("fast","detail"),state="readonly",width=12).pack(anchor="w")
        for label,var in (("Папка фотографий или задания (job.json)",self.job),
                          ("Отдельная папка модифицированного OpenMVS",self.engine)):
            ttk.Label(master,text=label).pack(anchor="w",pady=(4,0))
            row = ttk.Frame(master)
            row.pack(fill="x")
            ttk.Entry(row,textvariable=var,width=53).pack(side="left",fill="x",expand=True)
            def browse(variable=var):
                path = filedialog.askdirectory(parent=self)
                if path:
                    variable.set(path)
            ttk.Button(row,text="Выбрать…",command=browse).pack(side="left",padx=4)
        ttk.Label(master,text="Удалённые узлы (выберите 1–7):").pack(anchor="w",pady=(8,0))
        self.nodes = tk.Listbox(master,selectmode="multiple",height=6,exportselection=False)
        self.nodes.pack(fill="both",expand=True)
        self.refresh_nodes(set(range(min(7,len(self.codes)))))
        row = ttk.Frame(master)
        row.pack(fill="x",pady=4)
        ttk.Button(row,text="Добавить код…",command=self.add_node).pack(side="left")
        ttk.Button(row,text="Удалить выбранные",command=self.remove_nodes).pack(side="left",padx=5)
        ttk.Button(row,text="Ресурсы узлов…",command=self.show_resources).pack(side="left")
        row = ttk.Frame(master)
        row.pack(fill="x",pady=4)
        self.local_threads = tk.StringVar(master,value=str(self.default_threads))
        self.batch = tk.StringVar(master,value="256")
        ttk.Label(row,text="Потоки основного ПК").pack(side="left")
        ttk.Spinbox(row,from_=1,to=64,width=5,textvariable=self.local_threads).pack(side="left",padx=4)
        ttk.Label(row,text="Камер в пакете").pack(side="left",padx=(8,0))
        ttk.Spinbox(row,from_=1,to=1024,width=6,textvariable=self.batch).pack(side="left",padx=4)
        return self.nodes

    def show_resources(self):
        from resource_monitor import ResourceMonitor
        try:
            threads = int(self.local_threads.get())
            if not 1<=threads<=64:
                raise ValueError
        except ValueError:
            messagebox.showerror("Ресурсы","Укажите 1–64 потока CPU.",parent=self)
            return
        ResourceMonitor(self,self.codes,threads)

    def refresh_nodes(self,selected):
        from lan_features import Pairing
        self.nodes.delete(0,"end")
        for i,code in enumerate(self.codes):
            p = Pairing.parse(code)
            self.nodes.insert("end",f"{p.host}:{p.port}")
            if i in selected:
                self.nodes.selection_set(i)

    def add_node(self):
        from lan_features import Pairing
        code = simpledialog.askstring("Вычислительный узел","Вставьте код подключения:",show="*",parent=self)
        if not code or not code.strip():
            return
        try:
            pairing = Pairing.parse(code)
            selected = set(self.nodes.curselection())
            for i,old in enumerate(self.codes):
                p = Pairing.parse(old)
                if (p.host,p.port)==(pairing.host,pairing.port):
                    self.codes[i] = code.strip()
                    self.refresh_nodes(selected|{i})
                    return
            if len(self.codes)>=8:
                raise ValueError("Не более восьми сохранённых адресов; выберите до семи.")
            self.codes.append(code.strip())
            self.refresh_nodes(selected|{len(self.codes)-1})
        except Exception:
            messagebox.showerror("Узел","Некорректный код или превышен лимит адресов.",parent=self)

    def remove_nodes(self):
        selected = set(self.nodes.curselection())
        self.codes = [code for i,code in enumerate(self.codes) if i not in selected]
        self.refresh_nodes(set())

    def validate(self):
        try:
            job,engine = self.job.get().strip(),self.engine.get().strip()
            source_mode = self.source_mode.get()
            if not job or not Path(job).is_dir():
                raise ValueError("Выберите папку исходных данных.")
            if source_mode == "job" and dense_job_report(Path(job)) is None:
                raise ValueError("Выберите папку с job.json и workspace.")
            if source_mode not in ("photos","job") or self.quality.get() not in ("fast","detail"):
                raise ValueError("Некорректный источник или качество.")
            if not engine or not Path(engine).is_dir():
                raise ValueError("Выберите отдельную папку модифицированного OpenMVS.")
            threads,batch = int(self.local_threads.get()),int(self.batch.get())
            if not 1<=threads<=64 or not 1<=batch<=1024:
                raise ValueError("Потоки: 1–64; размер пакета: 1–1024.")
            codes = tuple(self.codes[i] for i in self.nodes.curselection())
            from distributed_depth import parse_pool
            parse_pool(json.dumps(codes))
            self.settings = (job,engine,threads,batch,codes,source_mode,self.quality.get())
        except (ValueError,OSError) as exc:
            messagebox.showerror("Настройки",str(exc),parent=self)
            return False
        return True

    def apply(self):
        self.result = self.settings


class ResearchMixin:
    def start_distributed_depth(self):
        if self.research_busy() or self.dense_queue_running():
            return
        # The stock OpenMVS path is intentionally not reused or overwritten.
        codes = [getattr(self,'node_code',''),*getattr(self,'dense_node_codes',[])]
        settings = DistributedSettingsDialog(self.root,codes,self.threads.get()).result
        if settings is None:
            return
        job,engine,threads,batch,selected,source_mode,quality = settings
        out = self.research_destination('distributed-depth')
        if out is not None:
            source_args = ['--images',job,'--quality',quality] if source_mode == 'photos' else ['--job',job]
            self.start_research('distributed-depth',out,
                [*source_args,'--output',out,'--openmvs-dir',engine,
                 '--threads',threads,'--batch-size',batch],shard_codes=selected)

    def start_resumable_depth(self):
        if self.research_busy() or self.dense_queue_running():
            return
        codes = [getattr(self,'node_code',''),*getattr(self,'dense_node_codes',[])]
        settings = DistributedSettingsDialog(self.root,codes,self.threads.get()).result
        if settings is None:
            return
        job,engine,threads,batch,selected,source_mode,quality = settings
        if not messagebox.askyesno('Контрольные результаты',
                'Выберите отдельную папку для хранения готовых пакетов. '
                'Она сохраняется после завершения и может занимать много места. '
                'Для продолжения выберите ту же папку, исходные фото или задание, качество и размер пакета.',parent=self.root):
            return
        resume = filedialog.askdirectory(title='Папка контрольных результатов',parent=self.root)
        if not resume:
            return
        out = self.research_destination('distributed-depth')
        if out is not None:
            self.start_research('distributed-depth',out,
                [*(['--images',job,'--quality',quality] if source_mode == 'photos' else ['--job',job]),'--output',out,'--openmvs-dir',engine,
                 '--threads',threads,'--batch-size',batch,'--resume-dir',resume],shard_codes=selected)

    def show_node_resources(self):
        from resource_monitor import ResourceMonitor
        try:
            threads = int(self.threads.get())
            if not 1<=threads<=64:
                raise ValueError
        except (ValueError,TypeError):
            messagebox.showerror("Ресурсы","Укажите 1–64 потока CPU.",parent=self.root)
            return
        codes = [getattr(self,'node_code',''),*getattr(self,'dense_node_codes',[])]
        ResourceMonitor(self.root,codes,threads)

    def research_busy(self):
        return self.process or self.installing or self.detecting_hardware

    def dense_queue_running(self):
        dialog = getattr(self, "dense_queue_dialog", None)
        return bool(dialog is not None and dialog.winfo_exists() and dialog.executor.active)

    def research_destination(self, operation):
        parent = filedialog.askdirectory(title='Папка для нового результата', parent=self.root)
        return Path(parent)/f'{operation}-{uuid.uuid4().hex}' if parent else None

    def research_pick_ply(self, title):
        return filedialog.askopenfilename(title=title, filetypes=[('Binary PLY', '*.ply')], parent=self.root)

    def import_android_scan(self):
        if self.research_busy():
            return
        source = filedialog.askopenfilename(title='Съёмка Spatial Capture (Android)',
                    parent=self.root, filetypes=[('Spatial Capture ZIP', '*.zip')])
        if not source:
            return
        out = self.research_destination('android-capture')
        if out is not None:
            self.start_research('android', out, [source, out])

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
        out = self.research_destination('auto-sessions')
        if out is not None:
            args = [out,*clouds,'--distance',distance,'--min-overlap',fraction,
                    '--translation-limit',translation,'--rotation-limit-deg',rotation]
            if weak:
                args.append('--allow-bridges')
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

    def open_dense_queue(self):
        from dense_queue_ui import DenseQueueDialog
        try:
            dialog = getattr(self, 'dense_queue_dialog', None)
            if dialog is not None and dialog.winfo_exists():
                dialog.lift()
                return
            self.dense_queue_dialog = DenseQueueDialog(self)
        except Exception as error:
            messagebox.showerror('Очередь', str(error), parent=self.root)

    def finish_dense_queue(self, code):
        active = getattr(self, 'dense_queue_active', None)
        if active is None:
            return
        store, key, attempt, job_id = active
        self.dense_queue_active = None
        report = dense_job_report(self.result_dir, result=True) if code == 0 else None
        status = ('cancelled' if self.cancel_requested or code == 130 else
                  'succeeded' if report and report['job_id'] == job_id else 'failed')
        try:
            store.finish(key, attempt, status, None if status == 'succeeded' else 'See worker log')
        except Exception as error:
            status = 'failed'
            self.append_log(f'Не удалось обновить очередь: {error}\n')
        dialog = getattr(self, 'dense_queue_dialog', None)
        if dialog is not None and dialog.winfo_exists():
            dialog.on_finished(status)

    def select_research_engine(self, key, title):
        from engine_preferences import native_path, save
        paths = getattr(self, 'engine_paths', {})
        previous = native_path(paths.get(key), preserve_path=key == 'open3d_python')
        options = {}
        if previous is not None:
            options = {'initialdir': str(previous.parent), 'initialfile': previous.name}
        value = filedialog.askopenfilename(parent=self.root, title=title,
            filetypes=[('Программа', '*.exe'), ('Все файлы', '*')], **options)
        if not value:
            return None
        selected = native_path(value, preserve_path=key == 'open3d_python')
        if selected is None:
            messagebox.showerror('Движок не найден', 'Выберите существующий исполняемый файл, не скрипт.', parent=self.root)
            return None
        paths[key] = str(selected)
        self.engine_paths = paths
        try:
            save(paths)
        except (OSError, ValueError):
            messagebox.showwarning('Настройки', 'Не удалось сохранить путь. Он доступен до закрытия приложения.', parent=self.root)
        return str(selected)

    def show_external_engines(self):
        from engine_preferences import LABELS, inventory
        paths = getattr(self, 'engine_paths', {})
        dialog = tk.Toplevel(self.root)
        dialog.title('Внешние движки')
        dialog.transient(self.root)
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='Проверяется наличие файла, а не совместимость или GPU.', wraplength=500).pack(anchor='w')
        for key, label in LABELS.items():
            row = ttk.Frame(panel)
            row.pack(fill='x', pady=5)
            ttk.Label(row, text=label, width=17).pack(side='left')
            status = tk.StringVar()
            def refresh(k=key, v=status):
                item = inventory(getattr(self, 'engine_paths', {}))[k]
                v.set(('Файл найден: ' if item['available'] else 'Не найден: ' if item['configured'] else 'Не выбран') + item['path'])
            def choose(k=key, name=label, update=refresh):
                self.select_research_engine(k, name)
                update()
            ttk.Label(row, textvariable=status, wraplength=340).pack(side='left', fill='x', expand=True)
            ttk.Button(row, text='Выбрать…', command=choose).pack(side='right')
            refresh()
        ttk.Button(panel, text='Закрыть', command=dialog.destroy).pack(anchor='e', pady=(8,0))
        dialog.grab_set()
        dialog.wait_window()

    def export_visual_derivative(self, operation):
        if self.research_busy() or self.dense_queue_running():
            return
        glb = operation == 'optimize-glb'
        source = filedialog.askopenfilename(parent=self.root,
            title='Исходная модель GLB' if glb else 'Исходное облако LAS 1.4 / LAZ',
            filetypes=[('GLB', '*.glb')] if glb else [('LAS / LAZ', '*.las *.laz')])
        if not source:
            return
        engine = self.select_research_engine('gltfpack' if glb else 'pdal',
            'Проверенный gltfpack' if glb else 'Проверенный PDAL CLI')
        if not engine:
            return
        if glb:
            percent = simpledialog.askinteger('Оптимизация GLB',
                'Целевой процент треугольников (100 — без упрощения). Только визуальная копия.',
                minvalue=1, maxvalue=100, initialvalue=100, parent=self.root)
            if percent is None:
                return
            extra = ['--ratio', percent / 100]
        else:
            try:
                threads = int(self.threads.get())
                if not 1 <= threads <= 64:
                    raise ValueError()
            except (ValueError, TypeError):
                messagebox.showerror('Потоки CPU', 'Укажите число потоков от 1 до 64.', parent=self.root)
                return
            extra = ['--threads', threads]
        out = self.research_destination(operation)
        if out is not None:
            self.start_research(operation, out, [source, out, engine, *extra])

    def optimize_glb(self):
        self.export_visual_derivative('optimize-glb')

    def export_copc(self):
        self.export_visual_derivative('export-copc')

    def statistical_cleanup_scan(self):
        if self.research_busy() or self.dense_queue_running():
            return
        import importlib.util
        extra = []
        if getattr(sys, 'frozen', False) or importlib.util.find_spec('open3d') is None:
            messagebox.showinfo('Open3D — опциональный движок',
                'Выберите доверенный python.exe из отдельного окружения Python 3.12 '
                'с установленным open3d==0.19.0. Обычная очистка PLY не требует этого движка.',
                parent=self.root)
            engine = self.select_research_engine('open3d_python', 'Python 3.12 с Open3D 0.19.0')
            if not engine:
                return
            extra = ['--open3d-python', engine]
        source = self.research_pick_ply('Облако для статистической очистки')
        if not source:
            return
        neighbors = simpledialog.askinteger('Open3D', 'Число соседей (2–256)',
            initialvalue=20, minvalue=2, maxvalue=256, parent=self.root)
        if neighbors is None:
            return
        ratio = simpledialog.askfloat('Open3D', 'Порог стандартного отклонения',
            initialvalue=2.0, minvalue=.01, maxvalue=100, parent=self.root)
        if ratio is None:
            return
        retained = simpledialog.askinteger('Защита деталей', 'Минимальный процент оставшихся точек',
            initialvalue=85, minvalue=1, maxvalue=100, parent=self.root)
        if retained is None:
            return
        out = self.research_destination('clean-statistical')
        if out is not None:
            self.start_research('clean-statistical', out, [source, out, '--statistical-neighbors', neighbors,
                '--statistical-std-ratio', ratio, '--min-retained', retained/100, *extra])

    def replay_hip_dense(self):
        if self.research_busy() or self.dense_queue_running():
            return
        if not messagebox.askyesno('COLMAP HIP — эксперимент',
                'Нужна отдельная проверенная сборка COLMAP с HIP. '
                'Совместимость GPU не подтверждается приложением. '
                'Исходные камеры и фотографии останутся без изменений. Продолжить?',
                parent=self.root):
            return
        source = filedialog.askdirectory(title='Папка реконструкции или dense_workspace', parent=self.root)
        if not source:
            return
        engine = self.select_research_engine('hip', 'Отдельный COLMAP с HIP (не COLMAP-CL)')
        if not engine:
            return
        gpu = simpledialog.askinteger('GPU', 'Индекс GPU в выбранной сборке COLMAP',
            initialvalue=0, minvalue=0, maxvalue=63, parent=self.root)
        if gpu is None:
            return
        size = simpledialog.askinteger('Разрешение', 'Максимальный размер изображения, px',
            initialvalue=1600, minvalue=320, maxvalue=8192, parent=self.root)
        if size is None:
            return
        try:
            threads = int(self.threads.get())
            if not 1 <= threads <= 64:
                raise ValueError()
        except (ValueError, TypeError):
            messagebox.showerror('Потоки CPU', 'Укажите число потоков от 1 до 64.', parent=self.root)
            return
        out = self.research_destination('hip-dense')
        if out is not None:
            self.start_research('hip-replay', out, ['--workspace', source, '--output', out,
                '--colmap', engine, '--gpu-index', gpu, '--max-image-size', size, '--threads', threads])

    def prepare_dense_job(self):
        if self.research_busy():
            return
        source = filedialog.askdirectory(title='Папка реконструкции или dense_workspace', parent=self.root)
        if not source:
            return
        detail = messagebox.askyesnocancel('Качество плотного облака',
            'Да — детально (2560 px). Нет — быстро (1280 px).',
            parent=self.root)
        if detail is None:
            return
        out = self.research_destination('dense-job')
        if out is not None:
            self.start_research('dense-create', out, ['--workspace', source, '--output', out,
                                '--quality', 'detail' if detail else 'fast'], dense_action='create')

    def send_dense_job(self):
        if self.research_busy() or self.dense_queue_running():
            return
        if not self.node_code:
            messagebox.showinfo('Второй ПК', 'Подключите узел во вкладке «Оборудование». На узле запустите START_SECOND_PC.bat с параметром --dense-openmvs-dir и путём к OpenMVS.', parent=self.root)
            return
        source = filedialog.askdirectory(title='Папка подготовленного плотного задания (job.json)', parent=self.root)
        if not source:
            return
        if dense_job_report(Path(source)) is None:
            messagebox.showerror('Задание не найдено', 'Выберите папку с job.json и workspace.', parent=self.root)
            return
        out = self.research_destination('dense-result')
        if out is not None:
            self.start_research('dense-send', out, ['--job', source, '--output', out],
                                dense_action='send', node_code=self.node_code)

    def start_research(self, operation, out, args, *, dense_action=None, node_code='', shard_codes=None):
        if self.research_busy() or self.dense_queue_running():
            return
        cancel_dir = tempfile.TemporaryDirectory(prefix='spatial-research-cancel-')
        cancel_file = Path(cancel_dir.name)/'cancel'
        environment = {**os.environ, 'PYTHONUTF8':'1', 'PYTHONUNBUFFERED':'1'}
        environment.pop('SPATIAL_PHOTO_NODE', None)
        environment.pop('SPATIAL_PHOTO_SHARD_NODES', None)
        if shard_codes is not None:
            environment['SPATIAL_PHOTO_SHARD_NODES'] = json.dumps(shard_codes)
        if node_code:
            environment['SPATIAL_PHOTO_NODE'] = node_code
        command = (shard_command(args,cancel_file) if operation == 'distributed-depth'
                   else dense_job_command(dense_action, args, cancel_file) if dense_action
                   else research_command(operation, [*args, '--cancel-file', cancel_file]
                                         if operation in ('hip-replay', 'optimize-glb', 'export-copc', 'clean-statistical') else args))
        try:
            self.process = subprocess.Popen(command, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                env=environment, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except OSError as error:
            cancel_dir.cleanup()
            messagebox.showerror('Не удалось запустить', str(error), parent=self.root)
            return
        self.cancel_dir = cancel_dir
        self.cancel_file = cancel_file
        self.result_dir = out
        self.current_task = 'research-' + operation
        self.cancel_requested = self.close_after_cancel = False
        for button in (self.start_button, self.open_button, self.preview_button, self.mesh_button,
                       self.texture_button, self.install_button, self.install_cl_button, self.auto_button):
            button.configure(state='disabled')
        self.cancel_button.configure(state='normal')
        self.status.set('Проверка узлов распределённой реконструкции…' if shard_codes is not None else 'COLMAP: плотный расчёт, HIP запрошен…' if operation == 'hip-replay' else
            {'create':'Подготовка плотного задания…', 'send':'Подключение и отправка на второй ПК…'}.get(dense_action, 'Экспериментальная обработка на CPU…'))
        self.append_log(f'\nРезультат: {out}\n')
        self.progress.start(15)
        threading.Thread(target=self.consume, args=(self.process,), daemon=True).start()

    def finish_research(self, task, code):
        if task == 'research-dense-send':
            self.finish_dense_queue(code)
        if self.cancel_requested or code == 130:
            self.preview_button.configure(state='disabled')
            self.status.set('Обработка остановлена. Возможны частичные файлы.')
            return
        if task == 'research-distributed-depth':
            report = distributed_report(self.result_dir) if code == 0 else None
            self.preview_button.configure(state='normal' if report else 'disabled')
            if report:
                self.status.set(f"Распределённое облако: {report['point_count']} точек, {report['shard_count']} пакетов. Эксперимент.")
            else:
                self.status.set('Распределённый расчёт не завершён — смотрите журнал')
                messagebox.showerror('Распределённый расчёт','Нет подтверждённого результата. Проверьте журнал.',parent=self.root)
            return
        if code == 0 and task == 'research-dense-create':
            if dense_job_report(self.result_dir) is not None:
                self.preview_button.configure(state='disabled')
                self.status.set('Задание готово. Нажмите «Отправить плотное задание…».')
                return
        if code == 0 and task == 'research-dense-send':
            report = dense_job_report(self.result_dir, result=True)
            if report is not None:
                self.preview_button.configure(state='normal')
                self.status.set(f"Второй ПК: получено {report['point_count']} точек. Масштаб исходных камер не изменён.")
                return
        if code == 0 and task in ('research-optimize-glb', 'research-export-copc'):
            try:
                glb = task == 'research-optimize-glb'
                artifact = self.result_dir / ('visual.glb' if glb else 'cloud.copc.laz')
                path = self.result_dir/'report.json'
                if path.stat().st_size > 64 * 1024**2:
                    raise ValueError('report too large')
                report = json.loads(path.read_text(encoding='utf-8'))
                expected = 'meshoptimizer/gltfpack' if glb else 'PDAL writers.copc'
                if (report.get('backend') != expected or not artifact.is_file()
                        or artifact.stat().st_size == 0):
                    raise ValueError('invalid export')
                self.preview_button.configure(state='disabled')
                self.status.set('Визуальная копия GLB готова; исходная модель сохранена.' if glb
                    else 'COPC готов; проверены заголовки, точность не подтверждена.')
                return
            except (OSError, ValueError, AttributeError):
                pass
        if code == 0 and task == 'research-hip-replay':
            try:
                path = self.result_dir/'report.json'
                if path.stat().st_size > 64 * 1024**2:
                    raise ValueError('report too large')
                report = json.loads(path.read_text(encoding='utf-8'))
                if (report.get('schema') != 'spatial.photo.colmap-dense-replay.v1'
                        or type(report.get('point_count')) is not int or report['point_count'] < 1
                        or not (self.result_dir/'dense.ply').is_file()):
                    raise ValueError('invalid report')
                self.preview_button.configure(state='normal')
                self.status.set(f"COLMAP: {report['point_count']} точек. GPU и метрическая точность не подтверждены.")
                return
            except (OSError, ValueError, AttributeError):
                pass
        if code == 0 and task == 'research-android':
            report = android_report(self.result_dir)
            if report is not None and (report['frames'] or report['points']):
                if report['frames']:
                    self.images.set(str(self.result_dir/'images'))
                    if not self.destination.get().strip():
                        self.destination.set(str(self.result_dir.parent))
                self.preview_button.configure(state='normal' if report['points'] else 'disabled')
                self.status.set(f"Android: {report['frames']} кадров, {report['points']} точек. "
                                'Масштаб оценочный; точность не подтверждена.')
                return
        if code == 0 and task == 'research-video':
            try:
                manifest = json.loads((self.result_dir/'manifest.json').read_text(encoding='utf-8'))
                count = int(manifest['selected_frames'])
                if count < 1 or not (self.result_dir/'images').is_dir():
                    raise ValueError('missing frames')
                self.images.set(str(self.result_dir/'images'))
                if not self.destination.get().strip():
                    self.destination.set(str(self.result_dir.parent))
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
