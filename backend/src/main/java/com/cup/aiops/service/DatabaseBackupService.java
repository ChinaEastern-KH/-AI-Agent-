package com.cup.aiops.service;

import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;

import javax.sql.DataSource;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.sql.*;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 数据库定期自动备份机制：
 * - 默认每天 02:30 定时备份（cron 可配置 app.backup.cron，开关 app.backup.enabled）；
 * - 优先调用官方 mysqldump（单事务一致性快照），找不到 mysqldump 时自动降级为纯 JDBC 全量逻辑导出（DDL + INSERT）；
 * - 保留最近 N 份备份文件（app.backup.retention，默认 14 份），自动清理过期备份；
 * - 支持管理员通过 POST /api/system/backup 手动立即备份。
 */
@Slf4j
@Service
public class DatabaseBackupService {

    private static final DateTimeFormatter TS_FMT = DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss");

    private final DataSource dataSource;
    private final String backupDir;
    private final int retention;
    private final boolean enabled;
    private final String dbUrl;
    private final String dbUser;
    private final String dbPassword;

    public DatabaseBackupService(DataSource dataSource,
                                 @Value("${app.backup.dir:./backups}") String backupDir,
                                 @Value("${app.backup.retention:14}") int retention,
                                 @Value("${app.backup.enabled:true}") boolean enabled,
                                 @Value("${spring.datasource.url}") String dbUrl,
                                 @Value("${spring.datasource.username:root}") String dbUser,
                                 @Value("${spring.datasource.password:}") String dbPassword) {
        this.dataSource = dataSource;
        this.backupDir = backupDir;
        this.retention = retention < 1 ? 14 : retention;
        this.enabled = enabled;
        this.dbUrl = dbUrl;
        this.dbUser = dbUser;
        this.dbPassword = dbPassword == null ? "" : dbPassword;
    }

    @Scheduled(cron = "${app.backup.cron:0 30 2 * * ?}")
    public void scheduledBackup() {
        if (!enabled) return;
        try {
            Map<String, Object> r = backupNow("scheduled");
            log.info("定时数据库备份完成：{}", r.get("fileName"));
        } catch (Exception e) {
            log.error("定时数据库备份失败：{}", e.getMessage(), e);
        }
    }

    public synchronized Map<String, Object> backupNow(String trigger) throws Exception {
        Path dir = Paths.get(backupDir).toAbsolutePath().normalize();
        Files.createDirectories(dir);
        String name = "ai_ops_" + LocalDateTime.now().format(TS_FMT) + ".sql";
        Path target = dir.resolve(name);
        Path tmp = dir.resolve(name + ".tmp");

        String mode;
        String mysqldump = findMysqldump();
        if (mysqldump != null) {
            try {
                runMysqldump(mysqldump, tmp);
                mode = "mysqldump";
            } catch (Exception e) {
                log.warn("mysqldump 备份失败，改用 JDBC 逻辑导出：{}", e.getMessage());
                Files.deleteIfExists(tmp);
                jdbcDump(tmp);
                mode = "jdbc-logical";
            }
        } else {
            jdbcDump(tmp);
            mode = "jdbc-logical";
        }
        Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
        int deleted = cleanupOldBackups(dir);
        Map<String, Object> info = fileInfo(target.toFile());
        info.put("mode", mode);
        info.put("trigger", trigger);
        info.put("deletedOld", deleted);
        log.info("数据库备份成功：{}（{} 模式，{} KB）", name, mode, ((Long) info.get("sizeBytes")) / 1024);
        return info;
    }

    public List<Map<String, Object>> listBackups() {
        Path dir = Paths.get(backupDir).toAbsolutePath().normalize();
        List<Map<String, Object>> list = new ArrayList<>();
        if (!Files.exists(dir)) return list;
        try (var stream = Files.list(dir)) {
            stream.filter(p -> p.getFileName().toString().matches("ai_ops_.*\\.sql"))
                    .sorted(Comparator.comparing((Path p) -> p.getFileName().toString()).reversed())
                    .forEach(p -> list.add(fileInfo(p.toFile())));
        } catch (IOException ignored) {
        }
        return list;
    }

    public Map<String, Object> configInfo() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("enabled", enabled);
        m.put("dir", Paths.get(backupDir).toAbsolutePath().normalize().toString());
        m.put("retention", retention);
        m.put("cron", "0 30 2 * * ?（可通过 app.backup.cron 修改）");
        return m;
    }

    private int cleanupOldBackups(Path dir) {
        List<Path> files = new ArrayList<>();
        try (var stream = Files.list(dir)) {
            stream.filter(p -> p.getFileName().toString().matches("ai_ops_.*\\.sql")).forEach(files::add);
        } catch (IOException e) {
            return 0;
        }
        files.sort(Comparator.comparing((Path p) -> p.getFileName().toString()).reversed());
        int deleted = 0;
        for (int i = retention; i < files.size(); i++) {
            try {
                Files.deleteIfExists(files.get(i));
                deleted++;
            } catch (IOException ignored) {
            }
        }
        return deleted;
    }

    private String findMysqldump() {
        String custom = System.getenv("MYSQLDUMP_PATH");
        if (custom != null && Files.isExecutable(Paths.get(custom))) return custom;
        for (String candidate : List.of("mysqldump.exe", "mysqldump")) {
            try {
                Process p = new ProcessBuilder(candidate, "--version").redirectErrorStream(true).start();
                if (p.waitFor(5, TimeUnit.SECONDS) && p.exitValue() == 0) return candidate;
            } catch (Exception ignored) {
            }
        }
        String[] known = {
                "C:\\Program Files\\MySQL\\MySQL Server 8.0\\bin\\mysqldump.exe",
                ".runtime\\tools\\mysql-8.0.29-winx64\\bin\\mysqldump.exe"
        };
        for (String k : known) {
            if (Files.isExecutable(Paths.get(k))) return Paths.get(k).toAbsolutePath().toString();
        }
        // 从工作目录及其上级目录查找便携 MySQL（backend/ 启动时也能命中 ../.runtime/tools/mysql-*/bin/mysqldump.exe）
        Path cwd = Paths.get("").toAbsolutePath();
        for (Path base : List.of(cwd, cwd.getParent() != null ? cwd.getParent() : cwd)) {
            Path tools = base.resolve(".runtime").resolve("tools");
            if (!Files.isDirectory(tools)) continue;
            try (var stream = Files.list(tools)) {
                var hit = stream.filter(p -> p.getFileName().toString().startsWith("mysql"))
                        .map(p -> p.resolve("bin").resolve("mysqldump.exe"))
                        .filter(Files::isExecutable).findFirst();
                if (hit.isPresent()) return hit.get().toAbsolutePath().toString();
            } catch (IOException ignored) {
            }
        }
        String mysqlHome = System.getenv("MYSQL_HOME");
        if (mysqlHome != null) {
            Path p = Paths.get(mysqlHome, "bin", "mysqldump.exe");
            if (Files.isExecutable(p)) return p.toAbsolutePath().toString();
        }
        return null;
    }

    private void runMysqldump(String exe, Path out) throws Exception {
        Matcher m = Pattern.compile("jdbc:mysql://([^:/?]+)(?::(\\d+))?/([^?]+)").matcher(dbUrl);
        if (!m.find()) throw new IllegalStateException("无法解析数据库 URL");
        String host = m.group(1);
        String port = m.group(2) == null ? "3306" : m.group(2);
        String db = m.group(3);

        // 配置文件与临时输出都放在纯 ASCII 系统临时目录，避免 my_getopt / Windows ANSI argv 对中文路径解析异常
        Path tmpDir = Paths.get(System.getProperty("java.io.tmpdir")).toAbsolutePath();
        Path defaults = Files.createTempFile(tmpDir, "aiops-my-", ".cnf");
        Path tmpOut = Files.createTempFile(tmpDir, "aiops-dump-", ".sql");
        try {
            String cnf = "[client]\r\nhost=" + host + "\r\nport=" + port + "\r\nuser=" + dbUser
                    + "\r\npassword=" + dbPassword + "\r\n";
            Files.writeString(defaults, cnf, StandardCharsets.UTF_8);
            List<String> cmd = new ArrayList<>(List.of(
                    exe, "--defaults-extra-file=" + defaults.toAbsolutePath().toString().replace('\\', '/'),
                    "--single-transaction", "--skip-lock-tables", "--default-character-set=utf8mb4",
                    "--result-file=" + tmpOut.toAbsolutePath().toString().replace('\\', '/'), db));
            Process p = new ProcessBuilder(cmd).redirectErrorStream(true).start();
            String output = new String(p.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
            if (!p.waitFor(5, TimeUnit.MINUTES) || p.exitValue() != 0) {
                throw new IllegalStateException("mysqldump exit=" + p.exitValue() + " " + output);
            }
            if (!Files.exists(tmpOut) || Files.size(tmpOut) == 0) {
                throw new IllegalStateException("mysqldump 输出文件为空");
            }
            Files.copy(tmpOut, out, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(defaults);
            Files.deleteIfExists(tmpOut);
        }
    }

    /** 无 mysqldump 环境下的纯 JDBC 逻辑备份：导出全部表结构与数据 INSERT 语句 */
    private void jdbcDump(Path out) throws Exception {
        try (Connection conn = dataSource.getConnection();
             Writer w = new BufferedWriter(new OutputStreamWriter(Files.newOutputStream(out), StandardCharsets.UTF_8))) {
            String catalog = conn.getCatalog();
            w.write("-- AI-OPS JDBC logical backup\nUSE `" + catalog + "`;\nSET FOREIGN_KEY_CHECKS=0;\n");
            DatabaseMetaData meta = conn.getMetaData();
            List<String> tables = new ArrayList<>();
            try (ResultSet rs = meta.getTables(catalog, null, "%", new String[]{"TABLE"})) {
                while (rs.next()) tables.add(rs.getString("TABLE_NAME"));
            }
            for (String table : tables) {
                w.write("\nDROP TABLE IF EXISTS `" + table + "`;\n");
                try (Statement st = conn.createStatement(); ResultSet rs = st.executeQuery("SHOW CREATE TABLE `" + table + "`")) {
                    if (rs.next()) w.write(rs.getString(2) + ";\n");
                }
                try (Statement st = conn.createStatement(); ResultSet rs = st.executeQuery("SELECT * FROM `" + table + "`")) {
                    ResultSetMetaData md = rs.getMetaData();
                    int cols = md.getColumnCount();
                    while (rs.next()) {
                        StringBuilder sb = new StringBuilder("INSERT INTO `").append(table).append("` VALUES (");
                        for (int i = 1; i <= cols; i++) {
                            if (i > 1) sb.append(',');
                            Object v = rs.getObject(i);
                            if (v == null) sb.append("NULL");
                            else if (v instanceof Boolean b) sb.append(b ? "1" : "0");
                            else if (v instanceof Number) sb.append(v);
                            else sb.append('\'').append(String.valueOf(v).replace("\\", "\\\\").replace("'", "''")).append('\'');
                        }
                        w.write(sb.append(");\n").toString());
                    }
                }
            }
            w.write("\nSET FOREIGN_KEY_CHECKS=1;\n");
        }
    }

    private Map<String, Object> fileInfo(File f) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("fileName", f.getName());
        m.put("sizeBytes", f.length());
        m.put("createdAt", LocalDateTime.ofInstant(java.time.Instant.ofEpochMilli(f.lastModified()), java.time.ZoneId.systemDefault()));
        return m;
    }
}
