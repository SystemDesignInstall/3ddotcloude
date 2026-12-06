# Experimental OpenMVS reference-image sharding

Status: source-level prototype only. No native build or quality validation yet. The shipped
OpenMVS 2.4.0 binary, normal photogrammetry and LAN protocol remain unchanged.

## Why this change

The native initial photometric stage needs all calibrated neighboring images but
does not need other cameras' depth maps. The subsequent geometric-consistency
iterations need the complete preceding depth-map generation. Removing images
from the sparse model would change neighbor selection and camera identity.

The patch selects only the reference event queue after native full-scene
neighbor selection. It uses global image IDs (COLMAP IDs preserved by
InterfaceCOLMAP), not array indices. It refuses missing or duplicate references,
CUDA builds, geometric iterations, postprocessing, and normal fusion in shard
mode. An empty reference list preserves normal behavior. The full native scene
is retained on every worker; this does not reduce its image-loading RAM use.

## Source and build

Upstream: https://github.com/cdcseacave/openMVS/tree/58117204c86bbb11a0b25b26a8987676cf11274d
Version v2.4.0. Upstream is AGPL-3.0-or-later with attribution terms. Retain all
notices and provide corresponding source when required. Rebuild the application
and its libraries together; the patch changes a native C++ method signature.
Do not mix patched and stock DLLs. No modified engine binary is distributed.

```sh
git clone --branch v2.4.0 --recurse-submodules https://github.com/cdcseacave/openMVS.git
python openmvs_shard_patch.py --source openMVS --output spatial-reference.patch
git -C openMVS apply --check ../spatial-reference.patch
git -C openMVS apply ../spatial-reference.patch
```

Follow upstream build instructions and set `-DOpenMVS_USE_CUDA=OFF`.
Use the same tested CPU build and dependencies on all workers and coordinator.
The generator checks the three upstream Git blob hashes before producing a patch.
A native build is a separate acceptance gate, not implied by source matching.

## Proposed experiment (not a supported user workflow)

1. Prepare one immutable full workspace and a complete global camera inventory.
2. On two nodes, rebuild the identical scene and assign disjoint sets of global
   reference IDs. In separate fresh working directories, run the patched
   DensifyPointCloud with the same profile settings, plus:
   `--fusion-mode 1 --geometric-iters 0 --postprocess-dmaps 0 --spatial-reference-ids 1 2 3`
   (replace IDs with the assigned actual IDs; max 1024 per invocation).
3. Validate each raw map against job identity, engine build, camera poses,
   dimensions, assigned IDs and hash; require a complete, nonoverlapping set
   before global geometric refinement. Do not mix raw and final checkpoints.
4. On the coordinator, run the same full-scene build with the complete raw
   DMAP set, `--fusion-mode 0 --geometric-iters 2 --postprocess-dmaps 0`,
   without the reference selector. OpenMVS reuses initial DMAPs and performs
   both global geometric iterations before fusion. Verify that raw maps were
   actually reused and that all cameras participate.
5. Compare against a monolithic run of the same patched build without the
   selector using bidirectional same-frame QC; report per-stage wall time,
   transfer bytes and overhead on real data. Only then enable remote scheduling.

No raw-shard manifest, network transfer, native build or acceptance test has
been implemented yet. Do not use the patch for production reconstruction.


## Native CI acceptance

The separate `openmvs-native-shards.yml` workflow builds the patched CPU engine
from pinned upstream sources on Ubuntu 24.04. It runs two independent native
processes on one runner, validates exact disjoint camera coverage and initial-map
reuse during global refinement, checks two negative cases and applies the same
95% / 1% geometry gate. It publishes only patch and diagnostics, not engine
binaries. A first successful run is required; this is not yet a physical
multi-PC benchmark or a Windows build. The cache-reuse marker is diagnostic.


## Переносимый план начальных карт (эксперимент, Python CLI)

Новый модуль `initial_depth_shards.py` отделяет план, отдельные результаты
и полный барьер начальных карт. Пока только ручная передача каталогов; требуется
отдельно собранный модифицированный CPU OpenMVS с теми же исполняемыми файлами
на всех узлах. Не включён в EXE, не заменяет штатный движок.

```powershell
python initial_depth_shards.py plan --job D:/job --output D:/plan --openmvs-dir D:/PatchedOpenMVS --weights 32 16 --batch-size 256
python initial_depth_shards.py run --job D:/job --plan D:/plan --index 0 --threads 32 --output D:/shard0 --openmvs-dir D:/PatchedOpenMVS
python initial_depth_shards.py run --job D:/job --plan D:/plan --index 1 --threads 16 --output D:/shard1 --openmvs-dir D:/PatchedOpenMVS
python initial_depth_shards.py assemble --job D:/job --plan D:/plan --shards D:/shard0 D:/shard1 --output D:/initial-barrier --openmvs-dir D:/PatchedOpenMVS
```

Пример с двумя пакетами подходит, только если план действительно содержит
ровно два пакета; при большем количестве выполнить каждый index из plan.json.
Каждый исполнитель получает весь workspace; назначаются лишь опорные камеры.
Вес узла — заявленная вычислительная ёмкость, не прогноз скорости.
Проверяются идентификаторы плана, задания, движка, назначений, соседей, SHA-256
и полнота всех пакетов. Публикация результата в новую папку после проверки.
`barrier.json` намеренно отличается от `depth-report.json`: начальные карты
нельзя отправлять в обычный fuse, поскольку им ещё нужны глобальные
геометрические итерации. Следующий этап — отдельный координатор уточнения
и подтверждение нативного повторного использования всех начальных карт.


## Координатор глобального уточнения (эксперимент)

`python initial_depth_shards.py refine --job D:/job --plan D:/plan --barrier D:/initial-barrier --output D:/refined --openmvs-dir D:/PatchedOpenMVS --threads 32`

Проверяет полный барьер и хэши на свежей копии workspace, затем запрашивает две
глобальные геометрические итерации и fusion без повторного назначения камер.
Требует диагностический маркер повторного использования ровно каждой начальной
карты; отсутствующие или дублированные ID приводят к отказу публикации.
Проверяет наличие всех итоговых DMAP, сохраняет PLY, result.json и refinement.log.
Результат можно проверить обычным portable_dense verify и compare.
Пока только исходный Python CLI, нативная проверка не завершена. Хэши EXE не
подтверждают идентичность DLL или калибровочных матриц внутри DMAP; необходимы
дальнейшие проверки и измерения перед сетевым использованием.

## Сопоставимый тест производительности

Native acceptance теперь использует отдельный свежий монолитный эталон на том
же workspace, с 4 потоками, тем же профилем, двумя геометрическими итерациями
и отключённой постобработкой. Начальное получение workspace исключается из
сравнения. В acceptance.json отдельно фиксируются время подготовки эталона,
плотного расчёта, параллельных пакетов, подготовки координатора, копирования и
проверки начальных карт, уточнения и fusion, а также полное время до QC.
Коэффициент времени относится только к двум процессам на одном CI-хосте;
не является ускорением двух физических ПК по LAN. Для реального сравнения
нужны отдельные компьютеры, одинаковый набор данных, измерение сетевой передачи
и пройденный геометрический QC.

## Возобновляемый исполнитель слота

На каждом компьютере с одинаковой сборкой патченного OpenMVS и проверенным
job/plan запустите:

```powershell
python shard_slot_runner.py --job D:/job --plan D:/plan --output D:/shards --openmvs-dir D:/PatchedOpenMVS --slot 0 --threads 16
```

На втором узле используйте его назначенный slot (например, 1). Все пакеты слота
выполняются последовательно. Повторный запуск проверяет уже опубликованные
shard.json, принадлежность плану, идентификаторы камер, размеры и SHA-256 всех
DMAP без их повторного копирования. Валидный пакет пропускается, отсутствующий
вычисляется, повреждённый блокирует продолжение без перезаписи. После отмены
можно продолжить тем же вызовом. Для сборки передайте каталоги всех пакетов
в assemble, а затем refine. Один исполнитель на слот; не запускайте два
процесса в одной папке результатов. Передача каталогов остаётся ручной;
сетевой диспетчер и нативная проверка двух физических ПК не реализованы.

## Экспериментальная передача пакета по LAN

На узле отдельно разрешите расчёт пакетов: `START_SECOND_PC.bat --shard-openmvs-dir D:/PatchedOpenMVS`.
В основном приложении используйте CLI `SpatialPhotoCloud.exe --initial-depth-shard send --job D:/job --plan D:/plan --index 0 --output D:/shard0` с кодом в `SPATIAL_PHOTO_NODE`.
Маршрут отдельный от обычного dense-job; проверяются TLS, токен, хеши исполняемых файлов, назначение и SHA-256 карт. Лимит архива 8 ГиБ. Без кэша каждый запрос передаёт полный workspace; автоматическое распределение пакетов пока отсутствует. Не включайте режим на штатном OpenMVS. Native acceptance остаётся обязательным; транспортные тесты используют подмену расчёта.

Кэш узла: `START_SECOND_PC.bat --shard-openmvs-dir D:/PatchedOpenMVS --shard-cache-gib 8`. По умолчанию выключен; 1–32 ГиБ, один проект на сеанс, временная папка автоматически удаляется при штатном завершении. При полном запросе проверяется копия workspace; повторные пакеты отправляют только три JSON. При промахе между health и POST запрос отклоняется (409), повторить вручную. Worker повторно проверяет хеши входов. Лимит относится к кэшу, а не суммарным временным файлам расчёта. Нативное доказательство reuse берётся из отдельного журнала DensifyPointCloud, поскольку консольный listener отключён во время оценки карт.

## Диспетчер нескольких LAN-узлов (CLI)

Передайте доверенные коды узлов через SPATIAL_PHOTO_NODES, по одному на строку.
Запустите shard_dispatcher.py --job ... --plan ... --output ... .
Диспетчер проверяет совместимость движка, подаёт пакеты из общей очереди
свободным узлам (один запрос на узел), исключает недоступный узел до следующего
запуска, возвращает неполученные пакеты в очередь и проверяет каждый результат.
Повторный запуск пропускает ранее проверенные пакеты. Если все узлы отказали,
возвращает неполный отчёт и код 2. Повреждённые результаты не перезаписываются.
Список путей полного отчёта используется в assemble. Не запускайте несколько
диспетчеров в одной папке. Не включён в GUI; физический LAN и производительность
не сертифицированы. Узлы должны иметь один и тот же патченный CPU OpenMVS.


## Единый координатор (эксперимент)

Узлы запускаются с явно разрешённым `--shard-openmvs-dir`, при желании с `--shard-cache-gib 8`. На основном ПК передайте массив кодов подключения через переменную окружения `SPATIAL_PHOTO_SHARD_NODES` (JSON array, 1–7 строк); не передавайте реальные коды в аргументах, логах или документах. Затем:

```powershell
SpatialPhotoCloud.exe --initial-depth-shard coordinate --job D:/job --output D:/distributed-result --openmvs-dir D:/PatchedOpenMVS --threads 32 --batch-size 256
```

Основной ПК тоже рассчитывает начальные карты. Все узлы должны пройти проверку совместимости до запуска. На каждом узле пакеты выполняются последовательно, на разных узлах параллельно; веса равны числу CPU-потоков. При ошибке отменяются остальные операции, неполный набор не публикуется. При штатном сбое временные пакеты удаляются; возобновление и автоматическое переназначение пока отсутствуют. Отмена через `--cancel-file`. Итоговая папка содержит portable dense result, план и `coordinator.json` с временами. Локальные тесты используют mock native operations; требуется отдельная нативная проверка и испытание физических ПК. GUI подключён (см. ниже).

Графический запуск: вкладка «Облака» → «Распределённое плотное облако (эксперимент)…». Выберите уже подготовленное задание, отдельный каталог модифицированного OpenMVS, 1–7 удалённых узлов, число потоков и камер в пакете. Узлы можно взять из текущих подключений или добавить в диалоге; код не отображается в списке, не сохраняется и не передаётся в аргументах процесса. Обычная папка OpenMVS не изменяется. Отмена через штатную кнопку. После подтверждённого завершения открывается доступ к просмотру PLY. Это не готовый расчёт напрямую из папки сырых фото: сначала нужна калиброванная dense_workspace и «Подготовить плотное задание». Нативная приёмка и испытания физических ПК ещё обязательны.

## Возобновляемый координатор

Новая кнопка «Возобновляемый распределённый расчёт…» использует тот же диалог,
но сохраняет исходные проверенные пакеты в отдельной выбранной папке.
CLI: coordinate с дополнительным --resume-dir D:/checkpoints/project.
Основной CPU и совместимые удалённые узлы получают пакеты из общей очереди;
отказавший узел исключается из текущего запуска. Другие узлы могут завершить
его задания. Повторный запуск с тем же job, размером пакета, исходной папкой
контрольных результатов и совместимым движком проверяет старый план и все
готовые пакеты. Изменение набора узлов не требует нового плана. Если полное
уточнение не удалось, повторно выполняется только барьер/уточнение, а не карты.
Результат публикуется отдельно после проверки; контрольные файлы остаются.
Папка .coordinator-lock блокирует параллельный запуск. После аварийного
завершения удалять её вручную можно только убедившись, что старый процесс
полностью остановлен. Потребуется дополнительное место на диске; не удаляйте
пакеты до успешной приёмки. Нативное ускорение и физическая LAN-приёмка не
подтверждены. Обычный coordinate без --resume-dir остаётся без изменений.


Непосредственный запуск из фотографий: в диалоге выберите «Исходные фотографии», качество fast/detail, папку фото и узлы. CLI: `SpatialPhotoCloud.exe --initial-depth-shard coordinate --images D:/photos --quality detail --output D:/result --openmvs-dir D:/PatchedOpenMVS --threads 32`. Отдельная подготовка без плотного расчёта: `SpatialPhotoCloud.exe --initial-depth-shard prepare-photos --images D:/photos --output D:/job --threads 32`. COLMAP строит разреженную модель, применяет прежний quality gate, undistort и формирует portable job. Начальные карты распределяются только после этого; повторного обычного плотного расчёта нет. Итог содержит calibration-report.json, camera_centers.csv и времена подготовки/полного расчёта. Промежуточные файлы пока временные; возобновление после сбоя не реализовано. Native acceptance остаётся обязательной.


Возобновляемый режим принимает готовое плотное задание или исходные фотографии (см. ниже).

## Диагностика ресурсов узлов

Отдельный аутентифицированный GET /v1/resources возвращает загрузку CPU
по системным счётчикам за 150 мс, доступную и общую RAM, логические CPU и
настроенные потоки. Windows/Linux; недоступные метрики — null, GPU/температуры
не измеряются. Сервер по-прежнему последовательный: снимок доступен между
заданиями, не во время блокирующего native расчёта. Таймаут диагностики не
означает, что узел отключён. Клиент probe_resources не меняет настройки.
Метрики не используются автоматически для расчёта весов или ускорения.

## Возобновление напрямую из фотографий

В окне «Возобновляемый распределённый расчёт…» выберите исходные фотографии,
качество, узлы, исходный размер пакета и отдельную папку контрольных данных.
CLI: coordinate --images D:/photos --quality detail --resume-dir D:/checkpoint
--output D:/result --openmvs-dir D:/PatchedOpenMVS --threads 32.
Калиброванный portable job и диагностика хранятся в prepared/job,
контракт исходных фотографий (имена, размеры, SHA-256, качество) — в
prepared/source.json, пакеты глубины — в depth/. Повторный запуск проверяет
исходники и готовые контрольные данные, затем продолжает с завершённых этапов.
Изменение фотографий, качества или диагностики требует новой папки.
Отмена внутри незавершённой калибровки не сохраняет её частичный результат.
Для повторного использования всё равно требуется доступ к исходным фото.
Папка .photo-coordinator-lock защищает от параллельного запуска; после аварии
снимайте блокировку только после проверки, что старый процесс остановлен.
Хранение калибровки и карт требует дополнительного дискового пространства.
Тесты с подменой нативных операций не заменяют реальный фото/LAN прогон.

### Окно ресурсов

«Оборудование» → «Ресурсы вычислительных узлов…» или кнопка «Ресурсы узлов…»
в диалоге распределённого расчёта. Отображаются логические CPU, настроенные
потоки, CPU %, доступная/общая RAM и время получения снимка. Опрос до восьми
удалённых узлов и основного ПК выполняется параллельно вне Tk-потока.
Коды подключения не отображаются. Недоступные данные обозначены прочерком;
«Нет ответа / занят» не означает подтверждённое отключение. GPU не измеряется.
Обновление по кнопке, а не непрерывное: последовательный HTTPServer не может
обслуживать ресурсный запрос во время расчёта. Параметры заданий не меняются.
