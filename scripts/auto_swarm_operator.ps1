# UI Automation helper for the SWARM local operator.
# Reads one JSON request on stdin and writes one JSON reply. It makes no
# permission decisions: scripts/auto_swarm_operator.py has already made them.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$reader = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), (New-Object System.Text.UTF8Encoding $false))
$q = $reader.ReadToEnd() | ConvertFrom-Json

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Drawing, System.Windows.Forms
Add-Type @'
using System; using System.Runtime.InteropServices;
public static class SwarmWin {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint f);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern void keybd_event(byte k, byte s, uint f, UIntPtr e);
}
'@
[void][SwarmWin]::SetProcessDPIAware()
$AE = [System.Windows.Automation.AutomationElement]
$hwnd = [IntPtr]([int64]$q.hwnd)

function Get-Root { $r = $AE::FromHandle($hwnd); if (-not $r) { throw 'Window not found.' }; $r }

function Set-Front {
  if ([SwarmWin]::IsIconic($hwnd)) { [void][SwarmWin]::ShowWindow($hwnd, 9) }
  for ($i = 0; $i -lt 5; $i++) {
    if ([SwarmWin]::GetForegroundWindow() -eq $hwnd) { return }
    # A tapped Alt key lets a background process hand over the foreground.
    [SwarmWin]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero); [SwarmWin]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
    [void][SwarmWin]::SetForegroundWindow($hwnd); Start-Sleep -Milliseconds 150
  }
  if ([SwarmWin]::GetForegroundWindow() -ne $hwnd) { throw 'Could not bring the window to the front; no input was sent.' }
}

function Get-Info($e) {
  $c = $e.Current; $v = $null; $p = $null
  if (-not $c.IsPassword -and $e.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$p)) {
    $v = [string]$p.Current.Value; if ($v.Length -gt 400) { $v = $v.Substring(0, 400) }
  }
  [ordered]@{ type = $c.ControlType.ProgrammaticName -replace '^ControlType\.', ''; name = $c.Name; id = $c.AutomationId
    enabled = $c.IsEnabled; password = $c.IsPassword; value = $v }
}

function Find-Target {
  $root = Get-Root
  $conds = @()
  if ($q.id)   { $conds += New-Object System.Windows.Automation.PropertyCondition($AE::AutomationIdProperty, [string]$q.id) }
  if ($q.name) { $conds += New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, [string]$q.name) }
  if (-not $conds) { throw 'An element name or id is required.' }
  $cond = if ($conds.Count -eq 1) { $conds[0] } else { New-Object System.Windows.Automation.AndCondition($conds) }
  $hits = @($root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond))
  if ($q.type) { $hits = @($hits | Where-Object { $_.Current.ControlType.ProgrammaticName -eq "ControlType.$($q.type)" }) }
  if ($hits.Count -eq 0) { throw 'No matching element.' }
  if ($hits.Count -gt 1) { throw "Ambiguous: $($hits.Count) matching elements. Add an id or type." }
  $hits[0]
}

function Find-Editor {
  $T = [System.Windows.Automation.ControlType]
  $or = New-Object System.Windows.Automation.OrCondition(
    (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $T::Document)),
    (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, $T::Edit)))
  $e = (Get-Root).FindFirst([System.Windows.Automation.TreeScope]::Descendants, $or)
  if (-not $e) { throw 'No text field found in that window.' }
  $e
}

try {
  $out = switch ($q.op) {
    'observe' {
      $list = New-Object System.Collections.ArrayList
      $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
      $queue = New-Object System.Collections.Queue; $queue.Enqueue((Get-Root))
      $visited = 0
      while ($queue.Count -gt 0 -and $list.Count -lt 120 -and $visited -lt 700) {
        $e = $queue.Dequeue(); $visited++
        try {
          $i = Get-Info $e
          if ($i.name -or $i.id -or $i.value) { [void]$list.Add($i) }
          $c = $walker.GetFirstChild($e)
          while ($c) { $queue.Enqueue($c); $c = $walker.GetNextSibling($c) }
        } catch { }
      }
      @{ elements = @($list) }
    }
    'focus' { Set-Front; @{ focused = $true } }
    'describe' { @{ element = (Get-Info (Find-Target)) } }
    'click' {
      $e = Find-Target; if (-not $e.Current.IsEnabled) { throw 'Element is disabled.' }
      $p = $null; $how = $null
      if ($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) { $p.Invoke(); $how = 'invoke' }
      elseif ($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$p)) { $p.Toggle(); $how = 'toggle' }
      elseif ($e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) { $p.Select(); $how = 'select' }
      elseif ($e.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$p)) {
        if ($p.Current.ExpandCollapseState -eq 'Expanded') { $p.Collapse() } else { $p.Expand() }; $how = 'expand' }
      else { throw 'Element exposes no supported click action.' }
      @{ clicked = (Get-Info $e).name; method = $how }
    }
    'type' {
      $e = if ($q.id -or $q.name) { Find-Target } else { Find-Editor }
      if ($e.Current.IsPassword) { throw 'Refused: password field.' }
      $p = $null
      if ($e.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$p) -and -not $p.Current.IsReadOnly) {
        $p.SetValue([string]$q.text); $how = 'value'
      } else {
        Set-Front; $e.SetFocus(); Start-Sleep -Milliseconds 120
        if ([SwarmWin]::GetForegroundWindow() -ne $hwnd) { throw 'Focus moved; nothing was typed.' }
        $safe = [regex]::Replace([string]$q.text, '[+^%~(){}\[\]]', '{$0}') -replace "`r?`n", '{ENTER}'
        [System.Windows.Forms.SendKeys]::SendWait($safe); $how = 'keys'
      }
      Start-Sleep -Milliseconds 200
      @{ typed_chars = ([string]$q.text).Length; method = $how }
    }
    'keys' { Set-Front; [System.Windows.Forms.SendKeys]::SendWait([string]$q.keys); @{ sent = [string]$q.keys } }
    'screenshot' {
      if ([int64]$hwnd -ne 0) {
        $r = New-Object SwarmWin+RECT; [void][SwarmWin]::GetWindowRect($hwnd, [ref]$r)
        $w = $r.R - $r.L; $h = $r.B - $r.T
        if ($w -le 0 -or $h -le 0 -or [SwarmWin]::IsIconic($hwnd)) { throw 'Window is minimized or has no size.' }
        $bmp = New-Object System.Drawing.Bitmap $w, $h; $g = [System.Drawing.Graphics]::FromImage($bmp)
        # PrintWindow captures this window only, never what happens to be in front of it.
        $dc = $g.GetHdc(); $ok = [SwarmWin]::PrintWindow($hwnd, $dc, 2); $g.ReleaseHdc($dc)
        if (-not $ok) { throw 'The window refused to be captured.' }
      } else {
        $b = [System.Windows.Forms.SystemInformation]::VirtualScreen
        $w = $b.Width; $h = $b.Height
        $bmp = New-Object System.Drawing.Bitmap $w, $h; $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
      }
      $bmp.Save([string]$q.path, [System.Drawing.Imaging.ImageFormat]::Png); $g.Dispose(); $bmp.Dispose()
      @{ width = $w; height = $h }
    }
    'recycle' {
      Add-Type -AssemblyName Microsoft.VisualBasic
      $fs = [Microsoft.VisualBasic.FileIO.FileSystem]
      if (Test-Path -LiteralPath $q.path -PathType Container) { $fs::DeleteDirectory($q.path, 'OnlyErrorDialogs', 'SendToRecycleBin') }
      else { $fs::DeleteFile($q.path, 'OnlyErrorDialogs', 'SendToRecycleBin') }
      @{ recycled = $q.path }
    }
    default { throw "Unknown operation: $($q.op)" }
  }
  $out.ok = $true
} catch { $out = @{ ok = $false; error = $_.Exception.Message } }
[Console]::Out.Write(($out | ConvertTo-Json -Depth 6 -Compress))
