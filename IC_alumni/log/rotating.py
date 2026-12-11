# IC_alumni/log/rotating.py
import os
import re
import gzip
import shutil
from logging.handlers import TimedRotatingFileHandler


class CompressedTimedRotatingFileHandler(TimedRotatingFileHandler):
    """
    依時間輪替，並只壓縮「剛輪替出來的舊檔」為 .gz。
    不會碰觸正在寫入的 baseFilename；超過 backupCount 的 .gz 由父類別清理。
    注意：多個 worker 同時寫入同一檔案時請改用 WatchedFileHandler + logrotate。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 讓父類別的 getFilesToDelete 也能辨識並清除 .gz 備份
        self.extMatch = re.compile(r"^\d{4}-\d{2}-\d{2}(_\d{2}-\d{2}(-\d{2})?)?(\.\w+)?(\.gz)?$", re.ASCII)

    def rotation_filename(self, default_name):
        return default_name + '.gz'

    def rotate(self, source, dest):
        # 只壓縮被輪替出來的 source（舊檔），再移除原檔
        if not os.path.exists(source):
            return
        with open(source, 'rb') as f_in, gzip.open(dest, 'wb') as f_out:
            shutil.copyfileobj(f_in, f_out)
        os.remove(source)
