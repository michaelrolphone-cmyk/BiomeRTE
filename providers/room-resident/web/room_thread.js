// Fetch private Room chat independently of slow state and image requests.
// The owner loop handles re-pairing. Keep the last transcript on failure.
export async function watchThread(refresh,wait,observing){
  while(true){
    try{await refresh()}
    catch(error){if(error.message!=='HTTP 401')console.warn('Room chat refresh failed',error)}
    await wait(observing()?1500:650);
  }
}
