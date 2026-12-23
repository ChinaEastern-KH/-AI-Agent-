package com.cup.aiops.controller;

import com.cup.aiops.common.RequireRole;
import com.cup.aiops.common.Result;
import com.cup.aiops.entity.SparePart;
import com.cup.aiops.service.SparePartService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;

@RestController
@RequestMapping("/api/spare-parts")
@RequiredArgsConstructor
public class SparePartController {

    private final SparePartService sparePartService;

    @GetMapping
    public Result<List<SparePart>> list(@RequestParam(required = false) String keyword,
                                        @RequestParam(required = false) Boolean lowStock) {
        return Result.ok(sparePartService.list(keyword, lowStock));
    }

    @PostMapping
    @RequireRole("ADMIN")
    public Result<SparePart> create(@RequestBody SparePart part) {
        return Result.ok(sparePartService.create(part));
    }

    @PutMapping("/{id}")
    @RequireRole("ADMIN")
    public Result<SparePart> update(@PathVariable Long id, @RequestBody SparePart part) {
        return Result.ok(sparePartService.update(id, part));
    }

    @DeleteMapping("/{id}")
    @RequireRole("ADMIN")
    public Result<Void> delete(@PathVariable Long id) {
        sparePartService.delete(id);
        return Result.ok();
    }
}