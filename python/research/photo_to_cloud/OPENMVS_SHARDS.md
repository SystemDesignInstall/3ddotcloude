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

## Экспериментальная передача одного пакета по LAN

На доверенном узле исходной Python-версии запустите lan_features.py с новым
явным параметром --shard-openmvs-dir (отдельная сборка патченного CPU OpenMVS).
Код подключения передаётся через SPATIAL_PHOTO_NODE, как для обычного LAN.
На координаторе вызовите lan_shards.py --job ... --plan ... --output ...
--openmvs-dir ... --index 0. Используется тот же TLS с проверкой отпечатка
сертификата и токеном; узел не принимает пути к исполняемым файлам от клиента.
Полный workspace передаётся для каждого запроса, один пакет на узел одновременно.
Полученный каталог проверяется по плану, назначению и хэшам перед публикацией.
Это не автоматический планировщик, не кеширование workspace на удалённом ПК
и не подтверждённое ускорение. Не включайте эксперимент на недоверенной сети.
