/**
 * BinlogViz - MySQL Binlog 可视化解析工具
 * Vue 3 Application
 */

const { createApp, ref, reactive, onMounted, nextTick, watch, computed } = Vue;

const app = createApp({
    setup() {
        // ===== State =====
        const currentPage = ref('dashboard');
        const apiBase = '/api';

        // Connection form
        const connForm = reactive({
            host: '127.0.0.1',
            port: 3306,
            user: 'root',
            password: '',
            charset: 'utf8mb4',
        });
        const connLoading = ref(false);
        const connResult = ref(null);

        // Parse form
        const parseForm = reactive({
            mode: 'file',
            work_type: '2sql',
            local_binlog_file: '',
            start_file: '',
            start_pos: null,
            stop_file: '',
            stop_pos: null,
            start_datetime: '',
            stop_datetime: '',
            databases: '',
            tables: '',
            sql_types: [],
            add_extra_info: false,
            do_not_add_prefix_db: false,
            full_columns: false,
            ignore_primary_key_for_insert: false,
            use_unique_key: false,
            file_per_table: false,
            threads: 8,
            timezone: 'Asia/Shanghai',
            big_trx_row_limit: 500,
            long_trx_seconds: 300,
            mysql8_features: true,
            parse_json_partial_update: true,
            track_invisible_columns: true,
        });
        const parseLoading = ref(false);
        const currentTaskId = ref(null);
        const taskProgress = reactive({
            status: 'pending',
            progress: 0,
            current_file: null,
            current_pos: null,
            events_processed: 0,
            sql_generated: 0,
            error: null,
            started_at: null,
            completed_at: null,
        });
        let progressTimer = null;

        // Results
        const resultData = reactive({
            events: [],
            total: 0,
            page: 1,
            page_size: 50,
            total_pages: 0,
        });
        const resultLoading = ref(false);
        const resultFilter = reactive({
            database: '',
            table: '',
            sql_type: '',
            search: '',
            mysql8_only: false,
        });
        const databaseList = ref([]);
        const tableList = ref([]);
        const detailDialogVisible = ref(false);
        const selectedEvent = ref(null);

        // Statistics
        const statsData = reactive({
            total_events: 0,
            total_sql: 0,
            insert_count: 0,
            update_count: 0,
            delete_count: 0,
            dml_stats: [],
            big_transactions: [],
            long_transactions: [],
            total_transactions: 0,
        });
        const dmlChart = ref(null);
        const tableChart = ref(null);

        // Tasks
        const tasks = ref([]);
        const quickStep = ref(0);

        // MySQL 8.0
        const mysql8Features = ref([]);
        const mysql8Config = ref([]);

        // ===== Computed =====
        const totalEvents = computed(() => statsData.total_events || 0);
        const totalSql = computed(() => statsData.total_sql || 0);
        const totalTransactions = computed(() => statsData.total_transactions || 0);
        const bigTrxCount = computed(() => (statsData.big_transactions || []).length);

        // ===== API helpers =====
        async function apiGet(path, params) {
            const url = new URL(apiBase + path, window.location.origin);
            if (params) {
                Object.entries(params).forEach(([k, v]) => {
                    if (v !== null && v !== undefined && v !== '') {
                        url.searchParams.append(k, v);
                    }
                });
            }
            const resp = await fetch(url);
            if (!resp.ok) {
                const err = await resp.json().catch(() => ({ detail: resp.statusText }));
                throw new Error(err.detail || `HTTP ${resp.status}`);
            }
            return resp.json();
        }

        async function apiPost(path, body) {
            const resp = await fetch(apiBase + path, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            if (!resp.ok) {
                const err = await resp.json().catch(() => ({ detail: resp.statusText }));
                throw new Error(err.detail || `HTTP ${resp.status}`);
            }
            return resp.json();
        }

        async function apiDelete(path) {
            const resp = await fetch(apiBase + path, { method: 'DELETE' });
            if (!resp.ok) {
                const err = await resp.json().catch(() => ({ detail: resp.statusText }));
                throw new Error(err.detail || `HTTP ${resp.status}`);
            }
            return resp.json();
        }

        // ===== Connection =====
        async function testConnection() {
            connLoading.value = true;
            try {
                const result = await apiPost('/connection/test', { ...connForm });
                connResult.value = result;
                if (result.success) {
                    ElementPlus.ElMessage.success('连接成功！' + (result.is_mysql8 ? ' (MySQL 8.0)' : ''));
                } else {
                    ElementPlus.ElMessage.error('连接失败: ' + result.message);
                }
            } catch (e) {
                ElementPlus.ElMessage.error('连接错误: ' + e.message);
                connResult.value = { success: false, message: e.message };
            } finally {
                connLoading.value = false;
            }
        }

        function selectBinlogFile(filename) {
            parseForm.start_file = filename;
            if (!parseForm.stop_file) {
                parseForm.stop_file = filename;
            }
            currentPage.value = 'parse';
            ElementPlus.ElMessage.info('已选择 binlog 文件: ' + filename);
        }

        // ===== Upload =====
        function handleUploadSuccess(response) {
            ElementPlus.ElMessage.success('上传成功: ' + response.filename + ' (' + response.size_human + ')');
            parseForm.local_binlog_file = response.path;
            if (!parseForm.start_file) {
                parseForm.start_file = response.filename;
            }
        }

        function handleUploadError() {
            ElementPlus.ElMessage.error('上传失败，请重试');
        }

        // ===== Parse =====
        async function startParse() {
            parseLoading.value = true;
            try {
                const params = { ...parseForm };
                if (connResult.value && connResult.value.success) {
                    params.mysql_config = { ...connForm };
                }
                // Convert sql_types array
                if (params.sql_types && params.sql_types.length > 0) {
                    // keep as array
                } else {
                    params.sql_types = null;
                }

                const result = await apiPost('/parse', params);
                currentTaskId.value = result.task_id;
                taskProgress.status = 'running';
                taskProgress.progress = 0;
                taskProgress.events_processed = 0;
                taskProgress.sql_generated = 0;

                ElementPlus.ElMessage.success('解析任务已启动: ' + result.task_id);
                startProgressPolling();
            } catch (e) {
                ElementPlus.ElMessage.error('启动解析失败: ' + e.message);
            } finally {
                parseLoading.value = false;
            }
        }

        function startProgressPolling() {
            if (progressTimer) clearInterval(progressTimer);
            progressTimer = setInterval(async () => {
                if (!currentTaskId.value) return;
                try {
                    const status = await apiGet('/parse/' + currentTaskId.value + '/status');
                    Object.assign(taskProgress, status);
                    if (status.status === 'completed' || status.status === 'failed') {
                        clearInterval(progressTimer);
                        progressTimer = null;
                        if (status.status === 'completed') {
                            ElementPlus.ElMessage.success('解析完成！');
                            loadStats();
                        } else {
                            ElementPlus.ElMessage.error('解析失败: ' + status.error);
                        }
                        loadTasks();
                    }
                } catch (e) {
                    console.error('Progress poll error:', e);
                }
            }, 1000);
        }

        function resetParseForm() {
            Object.assign(parseForm, {
                mode: 'file',
                work_type: '2sql',
                local_binlog_file: '',
                start_file: '',
                start_pos: null,
                stop_file: '',
                stop_pos: null,
                start_datetime: '',
                stop_datetime: '',
                databases: '',
                tables: '',
                sql_types: [],
                add_extra_info: false,
                do_not_add_prefix_db: false,
                full_columns: false,
                ignore_primary_key_for_insert: false,
                use_unique_key: false,
                file_per_table: false,
                threads: 8,
                timezone: 'Asia/Shanghai',
                big_trx_row_limit: 500,
                long_trx_seconds: 300,
                mysql8_features: true,
                parse_json_partial_update: true,
                track_invisible_columns: true,
            });
        }

        // ===== Results =====
        async function loadResults() {
            if (!currentTaskId.value) return;
            resultLoading.value = true;
            try {
                const params = {
                    page: resultData.page,
                    page_size: resultData.page_size,
                };
                if (resultFilter.database) params.database = resultFilter.database;
                if (resultFilter.table) params.table = resultFilter.table;
                if (resultFilter.sql_type) params.sql_type = resultFilter.sql_type;
                if (resultFilter.search) params.search = resultFilter.search;
                if (resultFilter.mysql8_only) params.mysql8_only = 'true';

                const result = await apiGet('/parse/' + currentTaskId.value + '/results', params);
                resultData.events = result.events || [];
                resultData.total = result.total || 0;
                resultData.page = result.page || 1;
                resultData.page_size = result.page_size || 50;
                resultData.total_pages = result.total_pages || 0;

                // Load filter options
                loadFilterOptions();
            } catch (e) {
                ElementPlus.ElMessage.error('加载结果失败: ' + e.message);
            } finally {
                resultLoading.value = false;
            }
        }

        async function loadFilterOptions() {
            if (!currentTaskId.value) return;
            try {
                const dbResult = await apiGet('/databases', { task_id: currentTaskId.value });
                databaseList.value = dbResult.databases || [];
                const tableResult = await apiGet('/tables', {
                    task_id: currentTaskId.value,
                    database: resultFilter.database || undefined,
                });
                tableList.value = tableResult.tables || [];
            } catch (e) {
                console.error('Load filter options error:', e);
            }
        }

        function handlePageChange(page) {
            resultData.page = page;
            loadResults();
        }

        function showEventDetail(event) {
            selectedEvent.value = event;
            detailDialogVisible.value = true;
        }

        async function exportSQL(type) {
            if (!currentTaskId.value) return;
            try {
                const url = apiBase + '/parse/' + currentTaskId.value + '/export?sql_type=' + type;
                const resp = await fetch(url);
                if (!resp.ok) throw new Error('Export failed');
                const blob = await resp.blob();
                const filename = currentTaskId.value + '_' + type + '.sql';
                const link = document.createElement('a');
                link.href = URL.createObjectURL(blob);
                link.download = filename;
                link.click();
                URL.revokeObjectURL(link.href);
                ElementPlus.ElMessage.success('导出成功: ' + filename);
            } catch (e) {
                ElementPlus.ElMessage.error('导出失败: ' + e.message);
            }
        }

        // ===== Statistics =====
        async function loadStats() {
            if (!currentTaskId.value) return;
            try {
                const result = await apiGet('/parse/' + currentTaskId.value + '/stats');
                Object.assign(statsData, result.stats || {});
                nextTick(() => {
                    renderCharts();
                });
            } catch (e) {
                console.error('Load stats error:', e);
            }
        }

        function renderCharts() {
            // DML Pie Chart
            if (dmlChart.value) {
                const chart = echarts.init(dmlChart.value);
                chart.setOption({
                    tooltip: { trigger: 'item', formatter: '{a} <br/>{b}: {c} ({d}%)' },
                    legend: { orient: 'vertical', left: 'left' },
                    series: [{
                        name: 'DML操作',
                        type: 'pie',
                        radius: ['40%', '70%'],
                        avoidLabelOverlap: false,
                        label: { show: true, formatter: '{b}: {c}' },
                        data: [
                            { value: statsData.insert_count || 0, name: 'INSERT', itemStyle: { color: '#409EFF' } },
                            { value: statsData.update_count || 0, name: 'UPDATE', itemStyle: { color: '#E6A23C' } },
                            { value: statsData.delete_count || 0, name: 'DELETE', itemStyle: { color: '#F56C6C' } },
                        ],
                    }],
                });
            }

            // Table Bar Chart
            if (tableChart.value) {
                const chart = echarts.init(tableChart.value);
                const stats = (statsData.dml_stats || []).slice(0, 15);
                chart.setOption({
                    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
                    legend: { data: ['INSERT', 'UPDATE', 'DELETE'] },
                    grid: { left: '3%', right: '4%', bottom: '15%', containLabel: true },
                    xAxis: {
                        type: 'category',
                        data: stats.map(s => s.database + '.' + s.table),
                        axisLabel: { rotate: 45, fontSize: 10 },
                    },
                    yAxis: { type: 'value' },
                    series: [
                        { name: 'INSERT', type: 'bar', stack: 'total', data: stats.map(s => s.insert_count), itemStyle: { color: '#409EFF' } },
                        { name: 'UPDATE', type: 'bar', stack: 'total', data: stats.map(s => s.update_count), itemStyle: { color: '#E6A23C' } },
                        { name: 'DELETE', type: 'bar', stack: 'total', data: stats.map(s => s.delete_count), itemStyle: { color: '#F56C6C' } },
                    ],
                });
            }
        }

        // ===== Tasks =====
        async function loadTasks() {
            try {
                const result = await apiGet('/tasks');
                tasks.value = result.tasks || [];
            } catch (e) {
                console.error('Load tasks error:', e);
            }
        }

        function viewTaskResults(taskId) {
            currentTaskId.value = taskId;
            resultData.page = 1;
            currentPage.value = 'results';
            loadResults();
            loadStats();
        }

        function viewTaskStats(taskId) {
            currentTaskId.value = taskId;
            currentPage.value = 'stats';
            loadStats();
        }

        async function deleteTask(taskId) {
            try {
                await ElementPlus.ElMessageBox.confirm('确定要删除此任务吗？', '提示', {
                    type: 'warning',
                });
                await apiDelete('/parse/' + taskId);
                if (currentTaskId.value === taskId) {
                    currentTaskId.value = null;
                }
                loadTasks();
                ElementPlus.ElMessage.success('任务已删除');
            } catch (e) {
                if (e !== 'cancel') {
                    ElementPlus.ElMessage.error('删除失败: ' + e.message);
                }
            }
        }

        // ===== MySQL 8.0 =====
        async function loadMysql8Features() {
            try {
                const result = await apiGet('/mysql8/features');
                mysql8Features.value = result.features || [];
                mysql8Config.value = result.recommended_config || [];
            } catch (e) {
                console.error('Load MySQL 8 features error:', e);
            }
        }

        // ===== Demo Mode =====
        async function createDemo() {
            try {
                ElementPlus.ElMessage.info('正在创建演示数据...');
                const result = await apiPost('/demo', {});
                currentTaskId.value = result.task_id;
                taskProgress.status = 'completed';
                taskProgress.progress = 100;
                taskProgress.events_processed = result.events_count;
                taskProgress.sql_generated = result.events_count;
                taskProgress.started_at = new Date().toISOString();
                taskProgress.completed_at = new Date().toISOString();

                // Load stats and results
                await loadStats();
                Object.assign(statsData, { total_events: result.events_count, total_sql: result.events_count });
                currentPage.value = 'results';
                loadResults();
                loadTasks();
                ElementPlus.ElMessage.success('演示数据已创建！共 ' + result.events_count + ' 条事件');
            } catch (e) {
                ElementPlus.ElMessage.error('创建演示数据失败: ' + e.message);
            }
        }

        // ===== Helpers =====
        function statusText(status) {
            const map = {
                pending: '等待中',
                running: '运行中',
                completed: '已完成',
                failed: '失败',
            };
            return map[status] || status;
        }

        function statusTagType(status) {
            const map = {
                pending: 'info',
                running: 'warning',
                completed: 'success',
                failed: 'danger',
            };
            return map[status] || 'info';
        }

        function sqlTypeTagType(type) {
            const map = {
                INSERT: 'primary',
                UPDATE: 'warning',
                DELETE: 'danger',
            };
            return map[type] || 'info';
        }

        // ===== Watchers =====
        watch(currentPage, (newPage) => {
            if (newPage === 'results' && currentTaskId.value) {
                loadResults();
            }
            if (newPage === 'stats' && currentTaskId.value) {
                loadStats();
            }
            if (newPage === 'dashboard') {
                loadTasks();
            }
        });

        // ===== Lifecycle =====
        onMounted(() => {
            loadTasks();
            loadMysql8Features();
        });

        return {
            // State
            currentPage,
            apiBase,
            connForm,
            connLoading,
            connResult,
            parseForm,
            parseLoading,
            currentTaskId,
            taskProgress,
            resultData,
            resultLoading,
            resultFilter,
            databaseList,
            tableList,
            detailDialogVisible,
            selectedEvent,
            statsData,
            dmlChart,
            tableChart,
            tasks,
            quickStep,
            mysql8Features,
            mysql8Config,
            // Computed
            totalEvents,
            totalSql,
            totalTransactions,
            bigTrxCount,
            // Methods
            testConnection,
            selectBinlogFile,
            handleUploadSuccess,
            handleUploadError,
            startParse,
            resetParseForm,
            loadResults,
            handlePageChange,
            showEventDetail,
            exportSQL,
            createDemo,
            viewTaskResults,
            viewTaskStats,
            deleteTask,
            statusText,
            statusTagType,
            sqlTypeTagType,
        };
    },
});

app.use(ElementPlus, { locale: ElementPlusLocaleZhCn });
app.mount('#app');
