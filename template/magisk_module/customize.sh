#!/system/bin/sh
# Dropping an invalid override during a staged upgrade would enable the build default.
install_dir="${MODPATH:?}"
active_dir="${NVBASE:-/data/adb}/modules/zygisk_il2cppdumper"
[ -d "$install_dir" ] && [ ! "$install_dir" -ef / ] || abort 'Invalid module directory'
# Validate settings before changing either one. A leftover staged
# selection must not take precedence over the user's active configuration.
for config in targets.txt verbose structured; do
  old="$active_dir/$config"
  dest="$install_dir/$config"
  for file in "$old" "$dest"; do
    if [ -L "$file" ] || { [ -e "$file" ] && [ ! -f "$file" ]; }; then
      abort "Expected a regular file at $file. Check $config before upgrading."
    fi
  done
  if [ -f "$dest" ] && [ ! -f "$old" ]; then
    abort "Unexpected staged $config. Check the previous installation before upgrading."
  fi
done
for config in targets.txt verbose structured; do
  old="$active_dir/$config"
  dest="$install_dir/$config"
  if [ -f "$old" ] && [ ! "$old" -ef "$dest" ]; then
    cp -f "$old" "$dest" || abort "Could not preserve $config"
  fi
done
# In-place upgrades can leave the retired v1.4.3 flag behind.
rm -f "$install_dir/unmount" || abort 'Could not remove obsolete module setting'
ui_print '- Enable Zygisk and reboot, then launch your authorized target app.'
if [ -f "$install_dir/targets.txt" ]; then
  ui_print '- Preserved targets.txt: it overrides the package selected in this build.'
  ui_print '- Remove targets.txt to use the new build target shown in module details.'
fi
