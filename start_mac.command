cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "未检测到 Python 3。请先安装 Python 3.11 或更高版本。"
  echo "Python 3 was not found. Install Python 3.11 or newer."
  read -r -p "Press Enter to close... "
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "Creating a virtual environment..."
  python3 -m venv .venv || {
    echo "创建虚拟环境失败。 / Failed to create the virtual environment."
    read -r -p "Press Enter to close... "
    exit 1
  }
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "找不到 .venv/bin/python。请删除 .venv 文件夹后重新运行。"
  echo ".venv/bin/python was not found. Delete the .venv folder and run this script again."
  read -r -p "Press Enter to close... "
  exit 1
fi

if ! .venv/bin/python -c "import fastapi" >/dev/null 2>&1; then
  echo "Installing dependencies..."
  .venv/bin/python -m pip install -r requirements.txt || {
    echo "安装依赖失败。 / Failed to install dependencies."
    read -r -p "Press Enter to close... "
    exit 1
  }
fi

(sleep 2 && open "http://127.0.0.1:8000") &
.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000
echo
echo "服务已停止。 / The server has stopped."
read -r -p "Press Enter to close... "
