package com.hackneycinema.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import com.hackneycinema.app.data.CinemaRepository
import com.hackneycinema.app.ui.HackneyCinemaScreen

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val repository = CinemaRepository(applicationContext)
        setContent {
            HackneyCinemaScreen(repository = repository)
        }
    }
}
