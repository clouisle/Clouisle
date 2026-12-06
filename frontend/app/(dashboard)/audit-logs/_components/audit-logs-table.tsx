"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "@/lib/i18n";
import {
    Table,
    TableBody,
    TableCell,
    TableHead,
    TableHeader,
    TableRow,
} from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Input } from "@/components/ui/input";
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { formatDateTime } from "@/lib/utils";
import {
    Download,
    Eye,
    Search,
    ChevronLeft,
    ChevronRight,
    ChevronsLeft,
    ChevronsRight,
    X,
    FileText,
    FileJson,
} from "lucide-react";
import { auditLogsApi, AuditLog, type AuditLogActionOption } from "@/lib/api/admin/audit-logs";
import { toast } from "sonner";
import { DataTableFacetedFilter } from "@/components/ui/data-table-faceted-filter";
import { AuditLogDrawer } from "./audit-log-drawer";
import { WorkflowRunDrawer } from "@/app/(dashboard)/activities/_components/workflow-run-drawer";
import { PermissionGuard } from "@/components/permission-guard";
import { useUrlSearchState } from "@/hooks/use-url-search-state";
import { useDebounce } from "@/hooks/use-debounce";

export function AuditLogsTable() {
    const t = useTranslations("auditLogs");
    const commonT = useTranslations("common");
    const locale = useLocale();
    const [logs, setLogs] = useState<AuditLog[]>([]);
    const [loading, setLoading] = useState(true);
    const [page, setPage] = useState(1);
    const [pageSize, setPageSize] = useState(20);
    const [totalPages, setTotalPages] = useState(0);
    const [selectedLog, setSelectedLog] = useState<AuditLog | null>(null);
    const [drawerOpen, setDrawerOpen] = useState(false);
    const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
    const [runDrawerOpen, setRunDrawerOpen] = useState(false);
    const [actionOptionsMeta, setActionOptionsMeta] = useState<AuditLogActionOption[]>([]);

    // Filters
    const [search, setSearch] = useUrlSearchState();
    const [statusFilter, setStatusFilter] = useState<string[]>([]);
    const [actionFilter, setActionFilter] = useState<string[]>([]);
    const debouncedSearch = useDebounce(search, 300);

    const loadLogs = async () => {
        try {
            setLoading(true);
            const params = {
                page,
                page_size: pageSize,
                search: debouncedSearch || undefined,
                status: statusFilter.length > 0 ? statusFilter : undefined,
                action: actionFilter.length > 0 ? actionFilter : undefined,
            };
            const data = await auditLogsApi.list(params);
            setLogs(data.items);
            setTotalPages(data.total_pages);
        } catch (error) {
            console.error("Failed to load audit logs:", error);
        } finally {
            setLoading(false);
        }
    };

    const loadActionOptions = async () => {
        try {
            const data = await auditLogsApi.getActions();
            setActionOptionsMeta(data);
        } catch (error) {
            console.error("Failed to load audit log actions:", error);
        }
    };

    const previousDebouncedSearch = useRef(debouncedSearch);
    useEffect(() => {
        const searchChanged = previousDebouncedSearch.current !== debouncedSearch;
        previousDebouncedSearch.current = debouncedSearch;
        if (searchChanged && page !== 1) {
            // A settled query starts from page 1; skipping this run avoids requesting
            // the page the query just abandoned.
            setPage(1);
            return;
        }
        loadLogs();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [debouncedSearch, page, pageSize, statusFilter, actionFilter]);

    useEffect(() => {
        loadActionOptions();
    }, []);

    const handlePageChange = (newPage: number) => {
        setPage(newPage);
    };

    const handlePageSizeChange = (newPageSize: number) => {
        setPageSize(newPageSize);
        setPage(1);
    };

    const handleExport = async (format: "csv" | "json") => {
        try {
            const params = {
                search: search || undefined,
                status: statusFilter.length > 0 ? statusFilter : undefined,
                action: actionFilter.length > 0 ? actionFilter : undefined,
            };
            const blob = await auditLogsApi.export(params, format);
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = `audit-logs-${format}-${Date.now()}.${format}`;
            document.body.appendChild(a);
            a.click();
            window.URL.revokeObjectURL(url);
            document.body.removeChild(a);
            toast.success(t("exportSuccess"));
        } catch (error) {
            console.error("Failed to export audit logs:", error);
        }
    };

    const resetFilters = () => {
        setSearch("");
        setStatusFilter([]);
        setActionFilter([]);
        setPage(1);
    };

    const hasFilters = search || statusFilter.length > 0 || actionFilter.length > 0;

    const handleViewDetails = (log: AuditLog) => {
        setSelectedLog(log);
        setDrawerOpen(true);
    };

    const getStatusBadge = (status: string) => {
        if (status === "success") {
            return <Badge className="bg-green-500">{t("statusSuccess")}</Badge>;
        }
        return <Badge variant="destructive">{t("statusFailed")}</Badge>;
    };

    const getOperationBadge = (operation: string) => {
        if (!operation) return null;
        const colors: Record<string, string> = {
            create: "bg-green-600",
            read: "bg-blue-500",
            update: "bg-amber-500",
            delete: "bg-red-600",
            execute: "bg-purple-600",
            import_preview: "bg-sky-500",
            import_install: "bg-emerald-600",
        };
        const key = `operation${operation.charAt(0).toUpperCase() + operation.slice(1)}`;
        return (
            <Badge className={colors[operation] || "bg-gray-500"}>
                {t.has(key) ? t(key) : operation}
            </Badge>
        );
    };

    const statusOptions = [
        { label: t("statusSuccess"), value: "success" },
        { label: t("statusFailed"), value: "failed" },
    ];

    const getTranslationKey = (translationKey: string) =>
        translationKey.startsWith("auditLogs.") ? translationKey.slice("auditLogs.".length) : translationKey;

    const getActionLabel = (action: string) => {
        const option = actionOptionsMeta.find((item) => item.value === action);
        if (!option) return action;
        const key = getTranslationKey(option.translation_key);
        return t.has(key) ? t(key) : option.fallback_label;
    };

    const getResourceTypeLabel = (resourceType: string) => {
        if (!resourceType) return "-";
        const key = `resourceType${resourceType.charAt(0).toUpperCase()}${resourceType.slice(1).replace(/_([a-z])/g, (_, c) => c.toUpperCase())}`;
        return t.has(key) ? t(key) : resourceType;
    };

    const actionOptions = useMemo(
        () => actionOptionsMeta.map((item) => {
            const key = getTranslationKey(item.translation_key);
            return {
                value: item.value,
                label: t.has(key) ? t(key) : item.fallback_label,
            };
        }),
        [actionOptionsMeta, t]
    );

    return (
        <>
            <Card>
                <CardHeader>
                    <CardTitle>{t("auditLogs")}</CardTitle>
                </CardHeader>
                <CardContent>
                    {/* Filters */}
                    <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between mb-4">
                        <div className="flex flex-1 items-center gap-2 flex-wrap">
                            <div className="relative flex-1 max-w-sm">
                                <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                                <Input
                                    placeholder={t("searchPlaceholder")}
                                    value={search}
                                    onChange={(e) => setSearch(e.target.value)}
                                    className="pl-8"
                                />
                            </div>

                            <DataTableFacetedFilter
                                title={t("filterByStatus")}
                                options={statusOptions}
                                selectedValues={new Set(statusFilter)}
                                onSelectionChange={(values) => {
                                    setStatusFilter(Array.from(values));
                                    setPage(1);
                                }}
                            />

                            <DataTableFacetedFilter
                                title={t("filterByAction")}
                                options={actionOptions}
                                selectedValues={new Set(actionFilter)}
                                onSelectionChange={(values) => {
                                    setActionFilter(Array.from(values));
                                    setPage(1);
                                }}
                                searchable
                            />

                            {hasFilters && (
                                <Button variant="ghost" onClick={resetFilters} className="h-8 px-2 lg:px-3">
                                    {commonT("reset")}
                                    <X className="ml-2 h-4 w-4" />
                                </Button>
                            )}
                        </div>

                        <PermissionGuard permission="audit:export">
                            <DropdownMenu>
                                <DropdownMenuTrigger
                                    render={
                                        <Button variant="outline">
                                            <Download className="h-4 w-4 mr-2" />
                                            {t("export")}
                                        </Button>
                                    }
                                />
                                <DropdownMenuContent align="end">
                                    <DropdownMenuItem onClick={() => handleExport("csv")}>
                                        <FileText className="h-4 w-4 mr-2" />
                                        {t("exportCSV")}
                                    </DropdownMenuItem>
                                    <DropdownMenuItem onClick={() => handleExport("json")}>
                                        <FileJson className="h-4 w-4 mr-2" />
                                        {t("exportJSON")}
                                    </DropdownMenuItem>
                                </DropdownMenuContent>
                            </DropdownMenu>
                        </PermissionGuard>
                    </div>

                    {/* Table */}
                    <div className="rounded-md border">
                        <Table>
                            <TableHeader>
                                <TableRow>
                                    <TableHead>{t("time")}</TableHead>
                                    <TableHead>{t("user")}</TableHead>
                                    <TableHead>{t("action")}</TableHead>
                                    <TableHead>{t("resourceType")}</TableHead>
                                    <TableHead>{t("resourceName")}</TableHead>
                                    <TableHead>{t("resourceId")}</TableHead>
                                    <TableHead>{t("operation")}</TableHead>
                                    <TableHead>{t("status")}</TableHead>
                                    <TableHead>{t("ipAddress")}</TableHead>
                                    <TableHead className="text-right">{t("actions")}</TableHead>
                                </TableRow>
                            </TableHeader>
                            <TableBody>
                                {loading ? (
                                    <TableRow>
                                        <TableCell colSpan={10} className="text-center">
                                            {t("loading")}
                                        </TableCell>
                                    </TableRow>
                                ) : logs.length === 0 ? (
                                    <TableRow>
                                        <TableCell colSpan={10} className="text-center">
                                            {t("noLogs")}
                                        </TableCell>
                                    </TableRow>
                                ) : (
                                    logs.map((log) => (
                                        <TableRow
                                            key={log.id}
                                            className="cursor-pointer hover:bg-muted/50"
                                            onClick={() => {
                                                const selection = window.getSelection();
                                                if (!selection || selection.toString() === "") {
                                                    handleViewDetails(log);
                                                }
                                            }}
                                        >
                                            <TableCell className="whitespace-nowrap">
                                                {formatDateTime(log.created_at, locale, "-", { withSeconds: true })}
                                            </TableCell>
                                            <TableCell>{log.username || t("system")}</TableCell>
                                            <TableCell>{getActionLabel(log.action)}</TableCell>
                                            <TableCell>{getResourceTypeLabel(log.resource_type)}</TableCell>
                                            <TableCell>{log.resource_name || "-"}</TableCell>
                                            <TableCell>
                                                {log.resource_type === "workflow_run" && log.resource_id ? (
                                                <Tooltip>
                                                    <TooltipTrigger
                                                        onClick={(e) => {
                                                            e.stopPropagation();
                                                            setSelectedRunId(log.resource_id!);
                                                            setRunDrawerOpen(true);
                                                        }}
                                                        render={
                                                            <Button
                                                                variant="ghost"
                                                                size="sm"
                                                                className="h-6 px-2 text-xs font-mono"
                                                            >
                                                                <Eye className="mr-1 h-3 w-3" />
                                                                {log.resource_id.length > 8 ? `${log.resource_id.slice(0, 8)}…` : log.resource_id}
                                                            </Button>
                                                        }
                                                    />
                                                    <TooltipContent>{`${t("resourceId")}: ${log.resource_id}`}</TooltipContent>
                                                </Tooltip>
                                                ) : log.resource_id ? (
                                                    <Tooltip>
                                                        <TooltipTrigger render={<span />} className="font-mono text-[11px] text-muted-foreground cursor-default">
                                                            {log.resource_id.length > 8 ? `${log.resource_id.slice(0, 8)}…` : log.resource_id}
                                                        </TooltipTrigger>
                                                        <TooltipContent>{`${t("resourceId")}: ${log.resource_id}`}</TooltipContent>
                                                    </Tooltip>
                                                ) : "-"}
                                            </TableCell>
                                            <TableCell>{getOperationBadge(log.operation)}</TableCell>
                                            <TableCell>{getStatusBadge(log.status)}</TableCell>
                                            <TableCell className="font-mono text-xs">
                                                {log.ip_address || "-"}
                                            </TableCell>
                                            <TableCell className="text-right">
                                                <Button
                                                    variant="ghost"
                                                    size="sm"
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        handleViewDetails(log);
                                                    }}
                                                >
                                                    <Eye className="h-4 w-4" />
                                                </Button>
                                            </TableCell>
                                        </TableRow>
                                    ))
                                )}
                            </TableBody>
                        </Table>
                    </div>

                    {/* Pagination */}
                    <div className="flex items-center justify-between mt-4">
                        <div className="flex items-center gap-2 text-sm text-muted-foreground">
                            <Select
                                value={pageSize.toString()}
                                onValueChange={(value) => handlePageSizeChange(Number(value))}
                            >
                                <SelectTrigger size="sm" className="w-18">
                                    <SelectValue />
                                </SelectTrigger>
                                <SelectContent side="top" alignItemWithTrigger={false}>
                                    <SelectItem value="10">10</SelectItem>
                                    <SelectItem value="20">20</SelectItem>
                                    <SelectItem value="50">50</SelectItem>
                                    <SelectItem value="100">100</SelectItem>
                                </SelectContent>
                            </Select>
                            <span>{t("rowsPerPage")}</span>
                        </div>

                        <div className="flex items-center gap-2">
                            <span className="text-sm text-muted-foreground">
                                {t("pageInfo", { page, total: totalPages || 1 })}
                            </span>

                            <div className="flex items-center gap-1">
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className="h-8 w-8"
                                    onClick={() => handlePageChange(1)}
                                    disabled={page === 1}
                                >
                                    <ChevronsLeft className="h-4 w-4" />
                                </Button>
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className="h-8 w-8"
                                    onClick={() => handlePageChange(page - 1)}
                                    disabled={page === 1}
                                >
                                    <ChevronLeft className="h-4 w-4" />
                                </Button>
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className="h-8 w-8"
                                    onClick={() => handlePageChange(page + 1)}
                                    disabled={page >= totalPages}
                                >
                                    <ChevronRight className="h-4 w-4" />
                                </Button>
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className="h-8 w-8"
                                    onClick={() => handlePageChange(totalPages)}
                                    disabled={page >= totalPages}
                                >
                                    <ChevronsRight className="h-4 w-4" />
                                </Button>
                            </div>
                        </div>
                    </div>
                </CardContent>
            </Card>

            {/* Details Drawer */}
            <AuditLogDrawer
                log={selectedLog}
                open={drawerOpen}
                onOpenChange={setDrawerOpen}
            />

            {/* Workflow Run Drawer */}
            <WorkflowRunDrawer
                runId={selectedRunId || ""}
                open={runDrawerOpen}
                onOpenChange={setRunDrawerOpen}
            />
        </>
    );
}
