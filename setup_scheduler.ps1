<#
.SYNOPSIS
    TW-4D-Momentum-Tracker Windows 本機排程管理工具（免管理員權限，支援錯過開機自動補跑）
.EXAMPLE
    .\setup_scheduler.ps1 install
    .\setup_scheduler.ps1 status
    .\setup_scheduler.ps1 uninstall
#>
param(
    [ValidateSet("install", "status", "uninstall")]
    [string]$Action = "install"
)

Set-Location $PSScriptRoot
python -m src.scheduler.win_scheduler $Action
