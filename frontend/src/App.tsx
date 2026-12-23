import { BrowserRouter, Navigate, Route, Routes, useParams } from 'react-router-dom';
import { ProjectFrame } from './components/AppLayout';
import { AuthProvider } from './context/AuthContext';
import { ToastProvider } from './context/ToastContext';
import Login from './pages/Login';
import Projects from './pages/Projects';
import Overview from './pages/Overview';
import Competitors from './pages/Competitors';
import Discovery from './pages/Discovery';
import Collection from './pages/Collection';
import Posts from './pages/Posts';
import Reviews from './pages/Reviews';
import Compare from './pages/Compare';
import Reports from './pages/Reports';
import Content from './pages/Content';

/** Old addresses keep working. */
const Moved = ({ to }: { to: string }) => {
  const { projectId } = useParams();
  return <Navigate to={`/projects/${projectId}/${to}`} replace />;
};

export default function App() {
  return (
    <AuthProvider>
      <ToastProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/dashboard" element={<Projects />} />
            <Route path="/projects/new" element={<Projects create />} />
            <Route path="/projects/:projectId" element={<ProjectFrame />}>
              <Route index element={<Overview />} />
              <Route path="competitors" element={<Competitors />} />
              <Route path="competitors/find" element={<Discovery />} />
              <Route path="discovery" element={<Moved to="competitors/find" />} />
              <Route path="scraping" element={<Collection />} />
              <Route path="posts" element={<Posts />} />
              <Route path="reviews" element={<Reviews />} />
              <Route path="strategy" element={<Compare />} />
              <Route path="intelligence" element={<Reports />} />
              <Route path="generate" element={<Content />} />
              <Route path="generations" element={<Moved to="generate" />} />
              <Route path="*" element={<Moved to="" />} />
            </Route>
            <Route path="*" element={<Navigate to="/dashboard" replace />} />
          </Routes>
        </BrowserRouter>
      </ToastProvider>
    </AuthProvider>
  );
}
