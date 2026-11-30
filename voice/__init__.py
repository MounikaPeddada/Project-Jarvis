def __init__(self):
        check_server()
        init_database()
        logger.info(get_index().start_background())
        warm_up()  # Warms up Ollama
        
        # ✅ Add this block to warm up the voice model
        try:
            load_voice()                     
            logger.info("🔊 Voice model loaded and ready!")
        except Exception as e:
            logger.warning("Voice not ready: %s", e)
            
        self.voice_on = True 
        self.parser = ToolCallParser()
        # ... rest of your init ...