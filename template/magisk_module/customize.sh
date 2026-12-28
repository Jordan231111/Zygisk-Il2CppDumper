#!/system/bin/sh
# Preserve user configuration across staged and in-place upgrades.
for config in targets.txt verbose; do
  old="${NVBASE:-/data/adb}/modules/zygisk_il2cppdumper/$config"
  if [ -f "$old" ] && [ "$old" != "$MODPATH/$config" ]; then
    cp -f "$old" "$MODPATH/$config" || abort "Could not preserve $config"
  fi
done
# In-place upgrades can leave the retired v1.4.3 flag behind.
rm -f "${MODPATH:?}/unmount" || abort 'Could not remove obsolete module setting'
ui_print '- Enable Zygisk and reboot, then launch your authorized target app.'
if [ -f "$MODPATH/targets.txt" ]; then
  ui_print '- Preserved targets.txt: it overrides the package selected in this build.'
  ui_print '- Remove targets.txt to use the new build target shown in module details.'
fi
