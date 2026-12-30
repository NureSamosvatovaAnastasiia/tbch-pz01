# Запуск мережі з трьох вузлів

```bash
pip install -r requirements.txt
python scripts/run_network.py
```

Вузли: http://127.0.0.1:5001, http://127.0.0.1:5002, http://127.0.0.1:5003. Зупинка: `Ctrl+C`.

Перевірка (в іншому терміналі):

```bash
python -m minichain status --node http://127.0.0.1:5001
```
