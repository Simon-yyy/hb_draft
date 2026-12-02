#!/bin/bash
set -e
echo "before:"
grep -A3 'Sessions:' /proc/fs/cifs/DebugData | head -8
sudo umount -l /mnt/tra_bk /mnt/std_bk || true
sudo mount /mnt/tra_bk
sudo mount /mnt/std_bk
echo "after:"
grep -A3 'Sessions:' /proc/fs/cifs/DebugData | head -8
touch /mnt/tra_bk/_wtest && rm /mnt/tra_bk/_wtest && echo "WRITE_OK"
