package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

@RestController
@RequestMapping("/api/files")
@RequiredArgsConstructor
public class FileController {

    @Value("${app.upload-dir:./uploads}")
    private String uploadDir;

    @PostMapping("/upload")
    @RequireRole({"ADMIN", "DISPATCHER", "ENGINEER", "OPERATOR"})
    public Result<Map<String, Object>> upload(@RequestParam("file") MultipartFile file) throws IOException {
        if (file == null || file.isEmpty()) {
            return Result.error(400, "请选择要上传的文件");
        }
        String original = file.getOriginalFilename() == null ? "file.jpg" : file.getOriginalFilename();
        String ext = original.contains(".") ? original.substring(original.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT) : "jpg";
        if (!java.util.List.of("jpg", "jpeg", "png", "webp").contains(ext)) {
            return Result.error(400, "仅支持 jpg/jpeg/png/webp 图片");
        }
        Path dir = Paths.get(uploadDir).toAbsolutePath().normalize();
        Files.createDirectories(dir);
        String fileName = UUID.randomUUID().toString().replace("-", "") + "." + ext;
        Path target = dir.resolve(fileName);
        file.transferTo(target.toFile());
        Map<String, Object> data = new HashMap<>();
        data.put("url", "/uploads/" + fileName);
        data.put("fileName", fileName);
        data.put("originalName", original);
        data.put("size", file.getSize());
        return Result.ok(data);
    }
}