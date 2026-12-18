"""AI-API-001 · 공유 폴더의 원본 파일 확인 및 읽기"""

from pathlib import Path
from stat import S_ISREG


class FileStorage:
    """공유 폴더에 저장된 원본 파일의 경로 검증과 읽기를 담당한다."""
    def __init__(self, storage_root: Path):
        # Spring과 FastAPI가 공유하는 원본 파일 저장 경로
        self._storage_root = storage_root

    def check_file(self, file_ref: str) -> None:
        """원본이 없거나 허용되지 않은 경로이면 FileNotFoundError를 발생시킨다."""
        self._resolve_file(file_ref)

    def read_file(self, file_ref: str) -> bytes:
        """검증된 원본 파일을 바이트 형태로 반환한다."""
        # 접수 이후 파일이 삭제되거나 경로가 변경될 수 있어 다시 검증한다.
        return self._resolve_file(file_ref).read_bytes()

    def _resolve_file(self, file_ref: str) -> Path:
        """공유 폴더 내부의 일반 파일인지 검증하고 실제 경로를 반환한다."""
        ref = Path(file_ref)

        # 절대 경로, 상위 폴더 접근, Windows 특수 경로, 널 문자를 차단한다.
        if ref.anchor or ".." in ref.parts or ":" in file_ref or "\x00" in file_ref:
            raise FileNotFoundError

        # 공유 폴더 자체가 없는 경우는 원본 파일 누락과 구분한다.
        try:
            root = self._storage_root.resolve(strict=True)
        except FileNotFoundError as exc:
            raise RuntimeError("공유 폴더를 찾을 수 없습니다.") from exc
        
        # 실제 경로를 확인하면서 존재하지 않는 파일을 걸러낸다.
        try:
            path = (root / ref).resolve(strict=True)
        except NotADirectoryError:
            # 경로 중간에 폴더 대신 파일이 있는 경우도 원본 누락으로 처리한다.
            raise FileNotFoundError from None

        # 실제 경로가 공유 폴더를 벗어나거나 일반 파일이 아니면 차단한다.
        if not path.is_relative_to(root) or not S_ISREG(path.stat().st_mode):
            raise FileNotFoundError

        return path